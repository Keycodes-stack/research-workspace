"""Project-less discovery for the new-project wizard (POST /discover).

Fast path only: ``search_papers`` does one round of parallel metadata calls
(OpenAlex + Europe PMC, Europe PMC capped at 12 s) and returns the papers the
APIs already know — about 5-12 s. It deliberately does NOT resolve full text
per paper and does NOT ingest anything: candidates are only embedded locally
to drop unrelated fields before listing. Ingest happens later, only
for the papers the user attaches, via POST /projects/{id}/sources/ingest-selected.

Why not ``discover`` (Mode A) here: that pipeline first searches 80 candidates
and then resolves a PDF for every candidate it may return — one Unpaywall call
plus one Europe PMC DOI lookup per paper, in sequential batches, each call
with up to 3 retries and a 30 s timeout. That per-paper resolution is what took
each wizard search ~2 minutes. The wizard only lists title / authors / venue /
year, and ingest-selected re-resolves and downloads the PDF itself, so the
search was paying for work the attach step already does. Nothing here weakens
what the search returns: the same APIs, the same keyword reduction, and the
same "usable" rule as before (a paper needs a PDF link or an abstract).
"""
from dataclasses import asdict

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from .auth import require_user
from .config import get_settings
from .deps import get_embedder
from .relevance import rerank_by_similarity
from .retrieval.models import Paper
from .retrieval.pipeline import search_papers

router = APIRouter(prefix="/discover", tags=["discovery"], dependencies=[Depends(require_user)])

# Papers fetched per search so the top_n slice survives the usable + term filters below.
# One OpenAlex page (max 200) + one Europe PMC page: still a single round of parallel calls.
SEARCH_POOL = 50


class DiscoverRequest(BaseModel):
    question: str = Field(min_length=3)
    required_terms: list[str] = []
    exclude_terms: list[str] = []
    from_year: int | None = None
    top_n: int = Field(default=8, ge=1, le=25)


def _mentions(paper: Paper, terms: list[str]) -> bool:
    """True when at least one term appears in the paper's title or abstract (same text
    ``ranking.rank`` filters on)."""
    text = f"{paper.title} {paper.abstract or ''}".lower()
    return any(t.lower() in text for t in terms)


def _usable(papers: list[Paper], req: DiscoverRequest) -> tuple[list[Paper], list[tuple[Paper, str]]]:
    """Keep the papers the wizard can actually show and attach, in search order.

    Mirrors Mode A's usability rule (a paper needs a PDF link or an abstract) and its
    required / excluded term filters, without re-scoring: ``search_papers`` already ranked
    by search relevance, authority and recency. ``from_year`` drops dated papers but keeps
    undated ones, as the old path did for Europe PMC (it never filtered them by year).
    """
    kept: list[Paper] = []
    dropped: list[tuple[Paper, str]] = []
    for p in papers:
        hit = next((t for t in req.exclude_terms if t.lower() in f"{p.title} {p.abstract or ''}".lower()), None)
        if hit:
            dropped.append((p, f"excluded_condition:{hit}"))
            continue
        if req.required_terms and not _mentions(p, req.required_terms):
            dropped.append((p, "condition_mismatch"))
            continue
        if req.from_year is not None and p.year is not None and p.year < req.from_year:
            dropped.append((p, "before_from_year"))
            continue
        if not p.pdf_url and not p.abstract:
            dropped.append((p, "no_text_available"))
            continue
        kept.append(p)
    return kept, dropped


@router.post("")
async def discover_papers(req: DiscoverRequest, embedder=Depends(get_embedder)):
    result = await search_papers(
        req.question,
        contact_email=get_settings().contact_email,
        limit=SEARCH_POOL,
    )
    papers, dropped = _usable(result.papers, req)
    # Keyword relevance alone lists unrelated fields in the wizard; keep only papers whose
    # title+abstract match the question (falls back to search order if embedding fails).
    papers, reranked = await rerank_by_similarity(embedder, req.question, papers)
    relevant = len(papers)
    papers = papers[: req.top_n]
    stats = {**result.stats, "returned": len(papers), "dropped": len(dropped)}
    if reranked:
        stats["relevant"] = relevant
    return {
        "papers": [asdict(p) for p in papers],
        "dropped": [{"title": p.title, "doi": p.doi, "reason": r} for p, r in dropped],
        "stats": stats,
        "errors": result.errors,
    }
