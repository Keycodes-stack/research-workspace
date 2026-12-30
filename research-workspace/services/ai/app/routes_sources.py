import asyncio
import logging
from dataclasses import asdict
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from .access import project_for_user, project_with
from .auth import require_user
from .governance import audit
from .clients import get_pool, get_s3
from .config import get_settings
from .deps import get_embedder, get_tokenizer, make_ingest_config
from .ingest import store
from .ingest.extraction import PdfError
from .ingest.service import build_session_sources, ingest_pdf
from .retrieval.http import make_client
from .retrieval.models import DiscoveryQuery, Origin, Paper, normalize_doi
from .relevance import rerank_by_similarity
from .categories import classify_source
from .retrieval.pipeline import discover

MIN_SOURCES_TO_SKIP = 10

log = logging.getLogger(__name__)


async def _embed_query(embedder, text: str):
    """Embed a search query with a generous bound: a wedged embedder answers 503 with a plain
    message instead of hanging the request. Cancellation still propagates."""
    try:
        return await asyncio.wait_for(asyncio.to_thread(embedder.embed_query, text), 120)
    except asyncio.TimeoutError:
        raise HTTPException(503, "Search is busy. Try again in a moment.") from None

# Every route here is scoped to a project the caller is a member of (404 otherwise); writing needs 'researcher'.
router = APIRouter(
    prefix="/projects/{project_id}", tags=["sources"], dependencies=[Depends(project_for_user)]
)


@router.post("/sources/upload", status_code=201, dependencies=[Depends(project_with("researcher"))])
async def upload_pdf(
    project_id: UUID,
    user: UUID = Depends(require_user),
    file: UploadFile = File(...),
    title: str | None = Form(None),
    pool=Depends(get_pool),
    s3=Depends(get_s3),
    embedder=Depends(get_embedder),
    tokenizer=Depends(get_tokenizer),
):
    """Mode B: add a PDF to a project's private repository."""
    s = get_settings()

    limit = s.max_pdf_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"PDF larger than {s.max_pdf_mb} MB")
    if not data.startswith(b"%PDF"):
        raise HTTPException(415, "not a PDF file")

    filename = file.filename or "upload.pdf"
    source_id = await pool.fetchval(
        """INSERT INTO sources (project_id, origin, title, filename, fulltext)
           VALUES ($1, 'user_upload', $2, $3, 'pending') RETURNING id""",
        project_id, title or filename.rsplit(".", 1)[0], filename,
    )
    key = f"projects/{project_id}/sources/{source_id}.pdf"
    try:
        await asyncio.wait_for(
            asyncio.to_thread(s3.put_object, Bucket=s.s3_bucket, Key=key, Body=data), 60)
    except asyncio.CancelledError:
        raise
    except Exception:
        log.exception("pdf archive failed for uploaded source %s", source_id)
        try:
            await pool.execute("UPDATE sources SET fulltext='failed' WHERE id=$1", source_id)
        except Exception:
            log.warning("could not mark uploaded source %s failed", source_id)
        raise HTTPException(502, "The PDF could not be stored. Try again.") from None
    await pool.execute("UPDATE sources SET storage_key=$2 WHERE id=$1", source_id, key)

    try:
        # Generous bound: a big PDF must succeed, not error; only a truly stuck ingest is cut off.
        n = await asyncio.wait_for(
            ingest_pdf(pool, source_id, data, make_ingest_config(embedder, tokenizer)), 1800)
    except PdfError as e:  # includes NoExtractableText; ingest_pdf already marked the source failed
        raise HTTPException(422, str(e))
    except asyncio.CancelledError:
        raise
    except Exception:
        log.exception("uploaded pdf ingest failed for source %s", source_id)
        try:
            await pool.execute("UPDATE sources SET fulltext='failed' WHERE id=$1", source_id)
        except Exception:
            log.warning("could not mark uploaded source %s failed", source_id)
        raise HTTPException(500, "The PDF could not be processed. Try again.") from None
    await audit(pool, project_id, user, "source.upload", "source", source_id, filename=filename, chunks=n)
    return {"source_id": str(source_id), "chunks": n, "filename": filename}


class SearchRequest(BaseModel):
    query: str = Field(min_length=2)
    source_ids: list[UUID]
    top_k: int = Field(default=8, ge=1, le=50)


@router.post("/search", dependencies=[Depends(project_with("researcher"))])
async def search(
    project_id: UUID,
    req: SearchRequest,
    pool=Depends(get_pool),
    embedder=Depends(get_embedder),
):
    """Cosine top-K over the chosen sources. Sources outside this project are
    silently ignored, so one project can never read another's documents."""
    allowed = await pool.fetch(
        "SELECT id FROM sources WHERE project_id=$1 AND id = ANY($2::uuid[])",
        project_id, req.source_ids,
    )
    q = await _embed_query(embedder, req.query)
    hits = await store.search_chunks(pool, q, [r["id"] for r in allowed], req.top_k)
    return {
        "hits": [{**asdict(h), "intact": h.intact()} for h in hits],
    }


@router.post("/sources/{source_id}/save-to-library", dependencies=[Depends(project_with("researcher"))])
async def save_to_library(project_id: UUID, source_id: UUID, user: UUID = Depends(require_user), pool=Depends(get_pool)):
    """Keep a paper that was found online: it moves from the research cache into the Knowledge Library."""
    row = await pool.fetchrow(
        "UPDATE sources SET in_library=TRUE WHERE id=$1 AND project_id=$2 RETURNING id, title", source_id, project_id)
    if not row:
        raise HTTPException(404, "source not found")
    await audit(pool, project_id, user, "source.save", "source", source_id, title=(row["title"] or "")[:120])
    return {"source_id": str(source_id), "in_library": True}


class DiscoverIngestRequest(BaseModel):
    question: str = Field(min_length=3)
    required_terms: list[str] = []
    exclude_terms: list[str] = []
    from_year: int | None = None
    top_n: int = Field(default=20, ge=1, le=100)
    candidate_pool: int = Field(default=120, ge=10, le=300)
    # False (default): skip the (slow) paper search when the project's discovered papers already answer
    # the question well. True: always search for more papers ("find more papers").
    force: bool = False


@router.post("/discover-and-ingest", dependencies=[Depends(project_with("researcher"))])
async def discover_and_ingest(
    project_id: UUID,
    req: DiscoverIngestRequest,
    user: UUID = Depends(require_user),
    pool=Depends(get_pool),
    s3=Depends(get_s3),
    embedder=Depends(get_embedder),
    tokenizer=Depends(get_tokenizer),
):
    """Mode A: find papers (OpenAlex -> Unpaywall -> Europe PMC), then chunk and embed them into the project's
    research cache (hidden from the Knowledge Library) so answers can be verified and cited with a link."""
    s = get_settings()
    if not req.force:
        # Already covered? Reuse what is indexed instead of re-searching and re-embedding on every question.
        known = await pool.fetch(
            "SELECT id FROM sources WHERE project_id=$1 AND origin <> 'user_upload'", project_id)
        if len(known) >= MIN_SOURCES_TO_SKIP:
            q = await _embed_query(embedder, req.question)
            hits = await store.search_chunks(pool, q, [r["id"] for r in known], 3)
            top = max((h.similarity for h in hits), default=0.0)
            if top >= s.similarity_threshold:
                return {"sources": [], "skipped": True, "reason": "already_covered",
                        "top_similarity": top, "existing_sources": len(known),
                        "discovery": {}, "dropped": [], "errors": []}
    found = await discover(
        DiscoveryQuery(req.question, req.required_terms, req.exclude_terms, req.from_year),
        contact_email=s.contact_email, top_n=req.top_n, candidate_pool=req.candidate_pool,
    )
    # Same relevance filter as the work-package search: keyword ranking alone stores
    # unrelated papers. Falls back to the discovery order if embedding fails.
    papers, reranked = await rerank_by_similarity(embedder, req.question, found.papers)
    async with make_client(s.contact_email) as client:
        results = await build_session_sources(
            pool, project_id, papers, make_ingest_config(embedder, tokenizer),
            client=client, max_pdf_bytes=s.max_pdf_mb * 1024 * 1024,
            store_pdf=lambda key, data: s3.put_object(Bucket=s.s3_bucket, Key=key, Body=data),
        )
    await audit(pool, project_id, user, "source.discover", "project", project_id, question=req.question[:200], found=len(results))
    return {
        "sources": [{**asdict(r), "source_id": str(r.source_id)} for r in results],
        "discovery": {**found.stats, "relevant": len(papers)} if reranked else found.stats,
        "dropped": [{"title": p.title, "doi": p.doi, "reason": r} for p, r in found.dropped],
        "errors": found.errors,
    }


def _norm_title(title: str) -> str:
    """Titles dedupe case- and whitespace-insensitively ('Solid-State  Batteries' == 'solid-state batteries')."""
    return " ".join(title.split()).casefold()


class SelectedPaper(BaseModel):
    """One paper as POST /discover returns it (the wizard's chosen papers). Only the fields stored on a
    source are modelled; the rest (score, relevance, fulltext) is discovery metadata, not source data."""
    doi: str | None = None
    title: str = Field(min_length=1)
    authors: list[str] = []
    venue: str | None = None
    year: int | None = None
    cited_by_count: int = Field(default=0, ge=0)
    abstract: str | None = None
    source_url: str | None = None
    pdf_url: str | None = None
    origin: Origin = "openalex"


class IngestSelectedRequest(BaseModel):
    papers: list[SelectedPaper] = Field(min_length=1, max_length=100)


@router.post("/sources/ingest-selected", dependencies=[Depends(project_with("researcher"))])
async def ingest_selected(
    project_id: UUID,
    req: IngestSelectedRequest,
    user: UUID = Depends(require_user),
    pool=Depends(get_pool),
    s3=Depends(get_s3),
    embedder=Depends(get_embedder),
    tokenizer=Depends(get_tokenizer),
):
    """Mode A (setup): ingest the papers the wizard chose pre-creation via POST /discover, so they become real
    project sources the work packages can then attach via PUT /tasks/{id}/sources. Same pipeline as
    /discover-and-ingest per paper (PDF if openly available, else the abstract; chunk + embed), shared via
    build_session_sources, not duplicated. Duplicates (same DOI, or same title when there is no DOI) are
    skipped and reported as already_known. A paper that cannot be ingested is reported in `skipped` with the
    reason, and no empty source row is left behind for it."""
    s = get_settings()
    existing = await pool.fetch(
        """SELECT s.id, s.doi, s.title, s.fulltext::text AS fulltext,
                  (SELECT count(*) FROM chunks c WHERE c.source_id = s.id) AS n
           FROM sources s WHERE s.project_id=$1""",
        project_id,
    )
    pre_ids = {r["id"] for r in existing}
    by_doi = {normalize_doi(r["doi"]): r for r in existing if normalize_doi(r["doi"])}
    by_title = {_norm_title(r["title"]): r for r in existing}

    outcomes: list[dict | None] = [None] * len(req.papers)
    norm_dois: list[str | None] = [None] * len(req.papers)
    alias_of: dict[int, int] = {}          # later request index -> first index with the same paper
    seen_doi: dict[str, int] = {}
    seen_title: dict[str, int] = {}
    to_ingest: list[tuple[int, Paper]] = []  # (request index, paper)

    async def _match(row: dict, i: int, paper: SelectedPaper) -> bool:
        """A row already in this project: already_known if it holds text, else clear the way (failed + empty)
        or report it (ingest still pending). Returns True when the paper is resolved here."""
        if row["fulltext"] in ("full_text", "abstract_only"):
            outcomes[i] = {"source_id": str(row["id"]), "title": paper.title, "doi": norm_dois[i],
                           "status": "already_known"}
            return True
        if row["fulltext"] == "failed" and row["n"] == 0:
            # Empty failed row: delete it so this paper can be ingested fresh (a retry, not a duplicate).
            await pool.execute("DELETE FROM sources WHERE id=$1", row["id"])
            return False
        outcomes[i] = {"title": paper.title, "doi": norm_dois[i],
                       "reason": "already in this project but its ingest is still pending; "
                                 "try again once it finishes"}
        return True

    for i, p in enumerate(req.papers):
        doi = normalize_doi(p.doi)
        norm_dois[i] = doi
        title = _norm_title(p.title)
        if doi and doi in seen_doi:
            alias_of[i] = seen_doi[doi]
            continue
        if title in seen_title:
            alias_of[i] = seen_title[title]
            continue
        resolved = False
        if doi and doi in by_doi:
            resolved = await _match(by_doi[doi], i, p)
        elif title in by_title:
            resolved = await _match(by_title[title], i, p)
        if resolved:
            continue
        if doi:
            seen_doi[doi] = i
        seen_title[title] = i
        to_ingest.append((i, Paper(
            title=p.title, doi=doi, authors=p.authors, venue=p.venue, year=p.year,
            cited_by_count=p.cited_by_count, abstract=p.abstract, source_url=p.source_url,
            pdf_url=p.pdf_url, origin=p.origin,
            category=classify_source(p.title, p.venue, p.source_url, p.abstract, p.origin),
        )))

    if to_ingest:
        async with make_client(s.contact_email) as client:
            results = await build_session_sources(
                pool, project_id, [p for _, p in to_ingest],
                make_ingest_config(embedder, tokenizer),
                client=client, max_pdf_bytes=s.max_pdf_mb * 1024 * 1024,
                store_pdf=lambda key, data: s3.put_object(Bucket=s.s3_bucket, Key=key, Body=data),
            )
        for (i, _), r in zip(to_ingest, results):
            paper = req.papers[i]
            if r.note == "reused":
                if r.fulltext == "failed":
                    outcomes[i] = {"title": paper.title, "doi": norm_dois[i],
                                   "reason": "already in this project but its previous ingest failed; "
                                             "no usable text stored"}
                else:
                    outcomes[i] = {"source_id": str(r.source_id), "title": paper.title, "doi": norm_dois[i],
                                   "status": "already_known"}
            elif r.fulltext in ("full_text", "abstract_only"):
                outcomes[i] = {"source_id": str(r.source_id), "title": paper.title, "doi": norm_dois[i],
                               "status": "ingested"}
            else:  # failed: never leave an empty source row behind for a paper this call created
                if r.source_id not in pre_ids:
                    await pool.execute("DELETE FROM sources WHERE id=$1", r.source_id)
                outcomes[i] = {"title": paper.title, "doi": norm_dois[i],
                               "reason": r.note or "ingest produced no usable text"}

    # A repeated paper in one request shares the first occurrence's outcome.
    for i, first in alias_of.items():
        first_outcome = outcomes[first]
        paper = req.papers[i]
        if first_outcome is None:
            outcomes[i] = {"title": paper.title, "doi": norm_dois[i], "reason": "duplicate of an earlier paper"}
        elif "status" in first_outcome:
            outcomes[i] = {"source_id": first_outcome["source_id"], "title": paper.title,
                           "doi": norm_dois[i], "status": "already_known"}
        else:
            outcomes[i] = {"title": paper.title, "doi": norm_dois[i], "reason": first_outcome["reason"]}

    sources = [o for o in outcomes if o is not None and "status" in o]
    skipped = [o for o in outcomes if o is not None and "status" not in o]
    await audit(pool, project_id, user, "source.ingest_selected", "project", project_id,
                selected=len(req.papers), ingested=sum(1 for o in sources if o["status"] == "ingested"),
                already_known=sum(1 for o in sources if o["status"] == "already_known"),
                failed=len(skipped))
    return {"sources": sources, "skipped": skipped}


# Knowledge Library across the caller's projects. Member-scoped like every other route:
# without project_id it lists the library sources of every project the caller belongs
# to (each row labelled with its project, never mixed); with ?project_id= only that
# project's, and a project the caller is not a member of is a 404.
knowledge_router = APIRouter(tags=["knowledge"])


@knowledge_router.get("/knowledge/sources")
async def knowledge_sources(project_id: UUID | None = None,
                            user: UUID = Depends(require_user), pool=Depends(get_pool)):
    if project_id is not None:
        member = await pool.fetchval(
            "SELECT 1 FROM project_members WHERE project_id=$1 AND user_id=$2",
            project_id, user)
        if not member:
            raise HTTPException(404, "project not found")
    rows = await pool.fetch(
        """SELECT s.id, s.project_id, p.name AS project_name, s.title, s.venue, s.year,
                  s.doi, s.category, s.provider, s.source_url, s.origin::text AS origin,
                  s.fulltext::text AS fulltext, s.filename, s.page_count, s.created_at,
                  (SELECT count(*) FROM chunks c WHERE c.source_id=s.id) AS chunks
           FROM sources s
           JOIN projects p ON p.id = s.project_id
           JOIN project_members m ON m.project_id = s.project_id AND m.user_id = $1
           WHERE s.in_library AND ($2::uuid IS NULL OR s.project_id = $2)
           ORDER BY p.name, s.created_at""",
        user, project_id)
    sources = []
    for row in rows:
        entry = dict(row)
        entry["id"] = str(entry["id"])
        entry["project_id"] = str(entry["project_id"])
        entry["url"] = (f"https://doi.org/{entry['doi']}" if entry.get("doi")
                        else entry.get("source_url"))
        entry["created_at"] = entry["created_at"].isoformat() if entry.get("created_at") else None
        sources.append(entry)
    return {"sources": sources, "project_id": str(project_id) if project_id else None}
