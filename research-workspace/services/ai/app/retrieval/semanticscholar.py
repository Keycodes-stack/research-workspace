"""Semantic Scholar discovery (free Graph API, no key; shared rate limit, so callers time-box it)."""
import httpx

from .http import get_json
from .models import Paper, normalize_doi

BASE = "https://api.semanticscholar.org/graph/v1/paper/search"
FIELDS = "title,abstract,year,venue,citationCount,authors,externalIds,openAccessPdf,url"


def parse_paper(w: dict) -> Paper | None:
    title = (w.get("title") or "").strip()
    if not title:
        return None
    doi = normalize_doi((w.get("externalIds") or {}).get("DOI"))
    pdf = (w.get("openAccessPdf") or {}).get("url")
    return Paper(
        title=title,
        doi=doi,
        authors=[a.get("name", "") for a in (w.get("authors") or []) if a.get("name")],
        venue=w.get("venue") or None,
        year=w.get("year"),
        cited_by_count=w.get("citationCount") or 0,
        abstract=w.get("abstract") or None,
        source_url=f"https://doi.org/{doi}" if doi else w.get("url"),
        pdf_url=pdf,
        origin="semantic_scholar",
        provider="semantic_scholar",
    )


async def search(client: httpx.AsyncClient, query: str, *, limit: int = 25) -> list[Paper]:
    data = await get_json(client, BASE, {"query": query, "limit": min(limit, 100), "fields": FIELDS},
                          retries=2, max_wait=5.0)
    if not data:
        return []
    papers = (parse_paper(w) for w in data.get("data", []))
    return [p for p in papers if p]
