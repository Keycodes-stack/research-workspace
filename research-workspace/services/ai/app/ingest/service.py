"""Ingestion: PDF/abstract -> chunks -> embeddings -> Postgres (one transaction)."""
import asyncio
import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

import asyncpg
import httpx

from ..retrieval.models import Paper
from . import store
from .chunking import chunk_lines
from .download import PdfDownloadError, download_pdf
from .embeddings import Embedder
from .extraction import Line, NoExtractableText, PdfError, clean, extract_lines
from .tokenizer import Tokenizer

log = logging.getLogger(__name__)


@dataclass
class IngestConfig:
    embedder: Embedder
    tokenizer: Tokenizer
    chunk_tokens: int = 512
    chunk_overlap: int = 64
    expected_dim: int = 768


async def _persist(
    pool: asyncpg.Pool, source_id: UUID, lines: list[Line], cfg: IngestConfig,
    *, fulltext: str, file_sha256: str | None = None, page_count: int | None = None,
) -> int:
    chunks = chunk_lines(lines, cfg.tokenizer, size=cfg.chunk_tokens, overlap=cfg.chunk_overlap)
    if not chunks:
        raise NoExtractableText("document produced no chunks")
    embeddings = await asyncio.to_thread(cfg.embedder.embed_documents, [c.text for c in chunks])
    if embeddings.shape != (len(chunks), cfg.expected_dim):
        raise ValueError(
            f"embedder returned {embeddings.shape}, expected ({len(chunks)}, {cfg.expected_dim}); "
            "the chunks.embedding column is vector(768)"
        )
    async with pool.acquire() as conn:
        async with conn.transaction():
            await store.insert_chunks(conn, source_id, chunks, embeddings)
            await conn.execute(
                "UPDATE sources SET fulltext=$2, file_sha256=$3, page_count=$4 WHERE id=$1",
                source_id, fulltext, file_sha256, page_count,
            )
    return len(chunks)


async def ingest_pdf(pool: asyncpg.Pool, source_id: UUID, pdf_bytes: bytes, cfg: IngestConfig) -> int:
    """Extract, chunk, embed and store a PDF. Returns the chunk count.
    Marks the source 'failed' if the PDF is unreadable or has no text layer."""
    try:
        lines, page_count = await asyncio.to_thread(extract_lines, pdf_bytes)
        return await _persist(
            pool, source_id, lines, cfg, fulltext="full_text",
            file_sha256=hashlib.sha256(pdf_bytes).hexdigest(), page_count=page_count,
        )
    except PdfError:
        await pool.execute("UPDATE sources SET fulltext='failed' WHERE id=$1", source_id)
        raise


async def ingest_abstract(pool: asyncpg.Pool, source_id: UUID, abstract: str, cfg: IngestConfig) -> int:
    """Fallback when no full text exists: ground answers in the verified abstract."""
    return await _persist(
        pool, source_id, [Line(text=clean(abstract))], cfg, fulltext="abstract_only"
    )


# One paper gets at most this long for its whole store (download + extract + embed + archive): a large
# PDF at the 50 MB cap fits comfortably, while a true stall is cut off at 3 minutes instead of freezing
# the "Stored N of M" counter for the rest of the run. A paper that misses it is recorded failed like
# any other paper failure, and the batch continues with the papers that stored.
PER_PAPER_TIMEOUT_S = 180

@dataclass
class SourceResult:
    source_id: UUID
    doi: str | None
    title: str
    fulltext: str          # full_text | abstract_only | failed
    chunks: int
    note: str = ""


INSERT_SOURCE = """
INSERT INTO sources (project_id, origin, doi, title, authors, venue, year,
                     cited_by_count, abstract, source_url, pdf_url, fulltext, in_library)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, 'pending', $12)
ON CONFLICT (project_id, doi) DO NOTHING
RETURNING id
"""


async def build_session_sources(
    pool: asyncpg.Pool,
    project_id: UUID,
    papers: list[Paper],
    cfg: IngestConfig,
    *,
    client: httpx.AsyncClient,
    max_pdf_bytes: int = 50 * 1024 * 1024,
    store_pdf: Callable[[str, bytes], None] | None = None,
    on_event: Callable[[str, dict], None] | None = None,
    concurrency: int = 3,
    in_library: bool = False,
    per_paper_timeout_s: float = PER_PAPER_TIMEOUT_S,
) -> list[SourceResult]:
    """Persist discovered papers as sources and ingest them. Tries the PDF first;
    on any download/parse failure falls back to the abstract."""
    emit = on_event or (lambda s, d: None)
    sem = asyncio.Semaphore(concurrency)

    async def _store_one(p: Paper, state: dict) -> SourceResult:
        async with sem:
            sid = await pool.fetchval(
                INSERT_SOURCE, project_id, p.origin, p.doi, p.title, p.authors, p.venue,
                p.year, p.cited_by_count, p.abstract, p.source_url, p.pdf_url, in_library,
            )
            state["sid"] = sid
            if sid is None:  # same DOI already in this project: reuse it
                row = await pool.fetchrow(
                    """SELECT s.id, s.fulltext::text AS fulltext,
                              (SELECT count(*) FROM chunks c WHERE c.source_id = s.id) AS n
                       FROM sources s WHERE project_id=$1 AND doi=$2""",
                    project_id, p.doi,
                )
                return SourceResult(row["id"], p.doi, p.title, row["fulltext"], row["n"], "reused")

            # One paper must never sink the whole batch: any failure (download, parser, S3, embedder, DB)
            # is logged and the paper falls back to its abstract, or is marked failed.
            note = ""
            if p.pdf_url:
                try:
                    data = await download_pdf(client, p.pdf_url, max_pdf_bytes)
                    n = await ingest_pdf(pool, sid, data, cfg)
                except Exception as e:
                    log.warning("pdf ingest failed for doi=%s: %s: %s", p.doi, e.__class__.__name__, e)
                    note = f"pdf failed ({e.__class__.__name__}: {e}); "
                else:
                    if store_pdf:
                        try:
                            key = f"projects/{project_id}/sources/{sid}.pdf"
                            await asyncio.to_thread(store_pdf, key, data)
                            await pool.execute("UPDATE sources SET storage_key=$2 WHERE id=$1", sid, key)
                        except Exception as e:  # the text is already indexed; archiving is best-effort
                            log.warning("pdf archive failed for doi=%s: %s: %s", p.doi, e.__class__.__name__, e)
                    emit("ingested", {"doi": p.doi, "fulltext": "full_text", "chunks": n})
                    return SourceResult(sid, p.doi, p.title, "full_text", n)

            if p.abstract:
                try:
                    n = await ingest_abstract(pool, sid, p.abstract, cfg)
                except Exception as e:
                    log.warning("abstract ingest failed for doi=%s: %s: %s", p.doi, e.__class__.__name__, e)
                    await pool.execute("UPDATE sources SET fulltext='failed' WHERE id=$1", sid)
                    return SourceResult(sid, p.doi, p.title, "failed", 0,
                                        note + f"abstract failed ({e.__class__.__name__}: {e})")
                if note:
                    # Record the fallback (with the download failure reason) in the
                    # logs: the stored row only carries fulltext='abstract_only',
                    # which cannot tell "no PDF offered" from "PDF download failed".
                    log.warning("pdf fallback to abstract for doi=%s: %s", p.doi, note.rstrip("; "))
                emit("ingested", {"doi": p.doi, "fulltext": "abstract_only", "chunks": n})
                return SourceResult(sid, p.doi, p.title, "abstract_only", n, note + "abstract fallback")

            await pool.execute("UPDATE sources SET fulltext='failed' WHERE id=$1", sid)
            return SourceResult(sid, p.doi, p.title, "failed", 0, note + "no text available")

    async def one(p: Paper) -> SourceResult | None:
        # A stalled paper must not freeze the batch: it gets its own deadline, and a paper that misses
        # it is recorded failed like any other paper failure, so gather() completes and the run continues
        # with the papers that stored. This holds even for a paper that never got a store slot (all
        # slots held by stalled papers, or its INSERT stalled): its timeout is recorded as a failed
        # source instead of raising, because one slow paper must never sink the whole run with a bare
        # TimeoutError. Only the per-paper timeout is caught here: an outer cancellation (the run being
        # cancelled, or the run timeout) raises CancelledError, which must keep propagating so the run
        # itself stops instead of limping on paper by paper.
        # Honest limit: wait_for cannot stop a sync embedding thread already running (to_thread) or a
        # boto3 call inside one — the await is cancelled promptly, but the thread finishes in the
        # background. The run still ends on time and frees its slot; the thread cannot block a retry.
        state: dict = {}
        try:
            return await asyncio.wait_for(_store_one(p, state), per_paper_timeout_s)
        except asyncio.TimeoutError:
            sid = state.get("sid")
            if sid is None:
                # No row exists to mark failed yet: record the paper as a failed source now. The
                # INSERT is a fast local write (the stall was the download/embed, never the INSERT),
                # and ON CONFLICT covers the case where the cancelled store did insert after all.
                log.warning("paper store timed out for doi=%s after %ss (before its store started)",
                            p.doi, per_paper_timeout_s)
                try:
                    sid = await pool.fetchval(
                        INSERT_SOURCE, project_id, p.origin, p.doi, p.title, p.authors, p.venue,
                        p.year, p.cited_by_count, p.abstract, p.source_url, p.pdf_url, in_library,
                    )
                    if sid is None:  # same DOI already in this project: reuse its stored state
                        row = await pool.fetchrow(
                            """SELECT s.id, s.fulltext::text AS fulltext,
                                      (SELECT count(*) FROM chunks c WHERE c.source_id = s.id) AS n
                               FROM sources s WHERE project_id=$1 AND doi=$2""",
                            project_id, p.doi,
                        )
                        if row is not None:
                            return SourceResult(row["id"], p.doi, p.title, row["fulltext"], row["n"], "reused")
                    else:
                        await pool.execute("UPDATE sources SET fulltext='failed' WHERE id=$1", sid)
                        return SourceResult(sid, p.doi, p.title, "failed", 0,
                                            f"timed out after {per_paper_timeout_s:g}s")
                except Exception:
                    log.warning("could not record timed-out source failed for doi=%s", p.doi)
                # Last resort: skip the paper. The batch still completes without it.
                return None
            log.warning("paper store timed out for doi=%s after %ss", p.doi, per_paper_timeout_s)
            try:
                await pool.execute("UPDATE sources SET fulltext='failed' WHERE id=$1", sid)
            except Exception:
                log.warning("could not mark timed-out source failed for doi=%s", p.doi)
            return SourceResult(sid, p.doi, p.title, "failed", 0,
                                f"timed out after {per_paper_timeout_s:g}s")

    return [r for r in await asyncio.gather(*(one(p) for p in papers)) if r is not None]
