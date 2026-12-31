"""Ingestion: PDF/abstract -> chunks -> embeddings -> Postgres (one transaction)."""
import asyncio
import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

import asyncpg
import httpx

from ..categories import classify_source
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


# One paper gets at most this long for its whole store (download + extract + embed + archive), counted
# from when its store actually starts, not from when it queued for a slot. Completion beats speed: the
# bound is generous so a slow-but-working paper still stores, and only a true stall is cut off. A paper
# that misses it is recorded failed like any other paper failure, and the batch continues.
PER_PAPER_TIMEOUT_S = 600

# A single PDF download gets at most this long: a slow-drip server must not hold the paper (and its
# store slot) forever. Missing it is just a pdf failure, so the paper still falls back to its abstract.
DOWNLOAD_TIMEOUT_S = 60

# The whole store phase gets at most this long, however many papers are queued: papers still unfinished
# when the budget runs out are recorded failed and the batch returns with whatever stored, so the run
# always reaches the models instead of dying at the run cap with nothing read.
INGEST_BUDGET_S = 1800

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
                     cited_by_count, abstract, source_url, pdf_url, fulltext, in_library, category, provider)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, 'pending', $12, $13, $14)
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
    ingest_budget_s: float = INGEST_BUDGET_S,
) -> list[SourceResult]:
    """Persist discovered papers as sources and ingest them. Tries the PDF first;
    on any download/parse failure falls back to the abstract. The batch always returns within
    ingest_budget_s: papers still unfinished then are recorded failed, never raised."""
    emit = on_event or (lambda s, d: None)
    sem = asyncio.Semaphore(concurrency)
    # PDF downloads are launched together before the store phase (filled in below, keyed by paper
    # index) so they run in parallel instead of queueing behind other papers' extract/embed work
    # inside the store slots. Each store still awaits its own download under its per-paper deadline,
    # and the batch budget and outer cancellation still bound the whole phase exactly as before.
    prefetched: dict[int, asyncio.Task] = {}

    async def _store_one(p: Paper, state: dict, index: int) -> SourceResult:
        sid = await pool.fetchval(
                INSERT_SOURCE, project_id, p.origin, p.doi, p.title, p.authors, p.venue,
                p.year, p.cited_by_count, p.abstract, p.source_url, p.pdf_url, in_library,
                # A paper stored without a category (selected-paper ingest, older
                # callers) is classified here, so it does not default to academic
                # and leave its real category at zero.
                (getattr(p, "category", None)
                 if getattr(p, "category", None) not in (None, "", "academic")
                 else classify_source(p.title, p.venue, p.source_url, p.abstract,
                                      getattr(p, "provider", None))),
                getattr(p, "provider", None) or p.origin,
            )
        state["sid"] = sid
        pdf_url, abstract = p.pdf_url, p.abstract
        if sid is None:  # same DOI already in this project
            row = await pool.fetchrow(
                """SELECT s.id, s.fulltext::text AS fulltext, s.abstract, s.pdf_url,
                          (SELECT count(*) FROM chunks c WHERE c.source_id = s.id) AS n
                   FROM sources s WHERE project_id=$1 AND doi=$2""",
                project_id, p.doi,
            )
            if row["n"] or row["fulltext"] != "failed":
                return SourceResult(row["id"], p.doi, p.title, row["fulltext"], row["n"], "reused")
            # A failed row with no chunks must not poison the paper forever: earlier stalls marked
            # top papers failed before their abstract fallback could run, and every later run then
            # reused the failed state and read nothing. Heal it: retry the ingest on the same row,
            # merging whatever the fresh search result and the stored row each have.
            sid = row["id"]
            state["sid"] = sid
            pdf_url = pdf_url or row["pdf_url"]
            abstract = abstract or row["abstract"]

        # One paper must never sink the whole batch: any failure (download, parser, S3, embedder, DB)
        # is logged and the paper falls back to its abstract, or is marked failed.
        note = ""
        if pdf_url:
            try:
                prefetch = prefetched.get(index)
                if prefetch is not None and pdf_url == p.pdf_url:
                    data = await prefetch
                else:
                    # The heal path merged a stored pdf_url that was not prefetched (the fresh
                    # search result had none): download it inline, as before.
                    data = await asyncio.wait_for(
                        download_pdf(client, pdf_url, max_pdf_bytes), DOWNLOAD_TIMEOUT_S)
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

        if abstract:
            try:
                n = await ingest_abstract(pool, sid, abstract, cfg)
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

    async def _record_failed(p: Paper, state: dict, note: str) -> SourceResult | None:
        """Record a paper whose store was cut off (its own deadline, or the batch budget) as a failed
        source, so the batch completes with the papers that stored. Never raises: worst case the paper
        is skipped (None) and the batch still returns."""
        sid = state.get("sid")
        if sid is None:
            # No row exists to mark failed yet: record the paper as a failed source now. The INSERT is
            # a fast local write (the stall was the download/embed, never the INSERT), and ON CONFLICT
            # covers the case where the cancelled store did insert after all.
            try:
                sid = await pool.fetchval(
                    INSERT_SOURCE, project_id, p.origin, p.doi, p.title, p.authors, p.venue,
                    p.year, p.cited_by_count, p.abstract, p.source_url, p.pdf_url, in_library,
                    getattr(p, "category", None) or "academic",
                    getattr(p, "provider", None) or p.origin,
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
                    return SourceResult(sid, p.doi, p.title, "failed", 0, note)
            except Exception:
                log.warning("could not record cut-off source failed for doi=%s", p.doi)
            # Last resort: skip the paper. The batch still completes without it.
            return None
        try:
            await pool.execute("UPDATE sources SET fulltext='failed' WHERE id=$1", sid)
        except Exception:
            log.warning("could not mark cut-off source failed for doi=%s", p.doi)
        return SourceResult(sid, p.doi, p.title, "failed", 0, note)

    async def one(p: Paper, state: dict, index: int) -> SourceResult | None:
        # A stalled paper must not freeze the batch: once it holds a store slot it gets its own
        # deadline, and a paper that misses it is recorded failed like any other paper failure, so the
        # batch completes and the run continues with the papers that stored. The slot is taken BEFORE
        # the deadline clock starts, so time spent queued behind slow papers does not eat the paper's
        # own budget and fail it before it even starts; the batch budget below bounds the total wait.
        # Only the per-paper timeout is caught here: an outer cancellation (the run being cancelled,
        # the run timeout, or the batch budget) raises CancelledError, which must keep propagating.
        # Honest limit: wait_for cannot stop a sync embedding thread already running (to_thread) or a
        # boto3 call inside one — the await is cancelled promptly, but the thread finishes in the
        # background. The run still ends on time and frees its slot; the thread cannot block a retry.
        async with sem:
            try:
                return await asyncio.wait_for(_store_one(p, state, index), per_paper_timeout_s)
            except asyncio.TimeoutError:
                log.warning("paper store timed out for doi=%s after %ss", p.doi, per_paper_timeout_s)
                return await _record_failed(p, state, f"timed out after {per_paper_timeout_s:g}s")

    if not papers:
        return []
    # Launch every PDF download now, in parallel (bounded), before any store slot is taken: a slow
    # host then overlaps the other papers' work instead of holding a store slot. Each download keeps
    # its own deadline; a failure (including that deadline) is delivered to the paper's store, which
    # records the same note and abstract fallback as an inline download failure did.
    download_sem = asyncio.Semaphore(8)

    async def _prefetch(p: Paper) -> bytes:
        async with download_sem:
            return await asyncio.wait_for(
                download_pdf(client, p.pdf_url, max_pdf_bytes), DOWNLOAD_TIMEOUT_S)

    prefetched.update(
        (i, asyncio.create_task(_prefetch(p))) for i, p in enumerate(papers) if p.pdf_url
    )

    async def _stop_prefetches() -> None:
        # Downloads nobody ended up awaiting (reused papers, cut-off stores) must not outlive the
        # batch or leak unretrieved exceptions.
        for t in prefetched.values():
            if not t.done():
                t.cancel()
        if prefetched:
            await asyncio.gather(*prefetched.values(), return_exceptions=True)

    states: list[dict] = [{} for _ in papers]
    tasks = [asyncio.create_task(one(p, state, i)) for i, (p, state) in enumerate(zip(papers, states))]
    try:
        _done, pending = await asyncio.wait(tasks, timeout=ingest_budget_s)
    except asyncio.CancelledError:
        # The run itself is being cancelled: asyncio.wait does not cancel its tasks, so do it here
        # and let the cancellation propagate, exactly as gather() would have.
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await _stop_prefetches()
        raise
    if pending:
        # Budget spent: cut off whatever is still storing (or still queued) and record it failed, so
        # the batch returns on time with the papers that stored instead of freezing the run.
        log.warning("ingest budget of %ss spent with %d of %d papers unfinished",
                    ingest_budget_s, len(pending), len(papers))
        for t in pending:
            t.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
    results: list[SourceResult] = []
    for p, state, t in zip(papers, states, tasks):
        if t.cancelled():
            recorded = await _record_failed(
                p, state, f"timed out after {ingest_budget_s:g}s (ingest budget)")
            if recorded is not None:
                results.append(recorded)
        elif t.result() is not None:
            results.append(t.result())
    await _stop_prefetches()
    return results
