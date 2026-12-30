"""Multiple targeted search queries from one research topic.

The model proposes queries when one is available; any failure falls back to deterministic facet
queries built from the topic words, so a run never depends on the model just to search.
"""
import asyncio
import json
import re

from .retrieval.pipeline import search_query

MAX_QUERIES = 6
_FACETS = (
    ("technical performance pressure temperature", "technical"),
    ("standards qualification requirements", "standards"),
    ("manufacturing production capacity suppliers", "manufacturing"),
    ("cost lifecycle economic feasibility", "commercial"),
    ("risks limitations failure degradation", "risk"),
    ("case study field performance", "industry"),
)


def deterministic_queries(topic: str, limit: int = MAX_QUERIES) -> list[str]:
    base = search_query(topic)
    words = base.split()
    core = " ".join(words[:8]) if words else topic.strip()
    if not core:
        return []
    queries = [core]
    for facet, _label in _FACETS:
        if len(queries) >= limit:
            break
        q = f"{core} {facet}"
        if q not in queries:
            queries.append(q)
    return queries[:limit]


def _clean(raw: list, topic: str, limit: int) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            continue
        q = re.sub(r"\s+", " ", item).strip(" \"'")[:160]
        key = q.lower()
        if len(q) >= 8 and key not in seen:
            seen.add(key)
            out.append(q)
        if len(out) >= limit:
            break
    return out


async def generate_queries(topic: str, llm=None, limit: int = MAX_QUERIES,
                           timeout_s: float = 60.0) -> list[str]:
    """Model-generated targeted queries with a deterministic fallback. Always returns >=1 query
    for a non-empty topic."""
    fallback = deterministic_queries(topic, limit)
    if llm is None or not topic.strip():
        return fallback
    system = ("You write literature search queries. Reply with a JSON array of short keyword search "
              "queries only, no other text.")
    user = (f"Research topic: {topic[:600]}\n"
            f"Write up to {limit} different targeted keyword queries a researcher would run in "
            "academic and technical databases for this topic. Cover different angles: technical "
            "performance, standards/qualification, manufacturing/supply, cost/economics, risks/"
            "limitations, and field case studies, where they fit the topic. Each query: 3-10 "
            "keywords, no question marks, no filler words.")
    try:
        raw = await asyncio.wait_for(llm.complete(system, user), timeout_s)
        match = re.search(r"\[.*\]", raw, re.S)
        parsed = json.loads(match.group(0)) if match else []
        queries = _clean(parsed if isinstance(parsed, list) else [], topic, limit)
        # Keep the plain topic query first so coverage never gets worse than the old single search.
        if fallback and fallback[0].lower() not in {q.lower() for q in queries}:
            queries = [fallback[0], *queries][:limit]
        return queries or fallback
    except Exception:
        return fallback


def deterministic_queries_with_angles(topic: str, limit: int = MAX_QUERIES) -> list[tuple[str, str]]:
    """Facet queries with their angle label, for the signals radar (which angle found evidence)."""
    base = search_query(topic)
    words = base.split()
    core = " ".join(words[:8]) if words else topic.strip()
    if not core:
        return []
    out: list[tuple[str, str]] = [("core", core)]
    for facet, label in _FACETS:
        if len(out) >= limit:
            break
        q = f"{core} {facet}"
        if q not in {x[1] for x in out}:
            out.append((label, q))
    return out[:limit]
