"""Crossref discovery (free API; polite pool via the client's mailto User-Agent)."""
import re

import httpx

from .http import get_json
from .models import Paper, normalize_doi

BASE = "https://api.crossref.org/works"
_TAG = re.compile(r"<[^>]+>")


def _abstract(raw: str | None) -> str | None:
    if not raw:
        return None
    text = re.sub(r"\s+", " ", _TAG.sub(" ", raw)).strip()
    return text or None


def parse_work(w: dict) -> Paper | None:
    titles = w.get("title") or []
    title = (titles[0] if titles else "").strip()
    if not title:
        return None
    doi = normalize_doi(w.get("DOI"))
    year = None
    for key in ("published-print", "published-online", "issued"):
        parts = ((w.get(key) or {}).get("date-parts") or [[]])[0]
        if parts and isinstance(parts[0], int):
            year = parts[0]
            break
    authors = [" ".join(x for x in (a.get("given"), a.get("family")) if x)
               for a in (w.get("author") or [])]
    pdf = next((lnk.get("URL") for lnk in (w.get("link") or [])
                if "pdf" in (lnk.get("content-type") or "")), None)
    venues = w.get("container-title") or []
    return Paper(
        title=title,
        doi=doi,
        authors=[a for a in authors if a],
        venue=venues[0] if venues else None,
        year=year,
        cited_by_count=w.get("is-referenced-by-count") or 0,
        abstract=_abstract(w.get("abstract")),
        source_url=f"https://doi.org/{doi}" if doi else w.get("URL"),
        pdf_url=pdf,
        origin="crossref",
        provider="crossref",
    )


async def search(client: httpx.AsyncClient, query: str, *, limit: int = 25) -> list[Paper]:
    data = await get_json(client, BASE, {
        "query.bibliographic": query, "rows": min(limit, 100),
        "select": "DOI,title,author,container-title,issued,published-print,published-online,"
                  "is-referenced-by-count,abstract,link,URL",
    }, retries=2, max_wait=5.0)
    items = ((data or {}).get("message") or {}).get("items") or []
    papers = (parse_work(w) for w in items)
    return [p for p in papers if p]
