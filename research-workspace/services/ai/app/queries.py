"""Multiple targeted search queries from one research topic.

The model proposes queries when one is available; any failure falls back to deterministic facet
queries built from the topic words, so a run never depends on the model just to search.

A work package also carries search angles (wp_angles): a commercial package searches the
commercial angle, a risk package the standards/risk angles, and so on. When angles are given,
both the model prompt and the deterministic fallback focus on those angles only; the plain core
query is always kept first so coverage never gets worse than the old single search.
"""
import asyncio
import json
import re

from .retrieval.pipeline import search_query

MAX_QUERIES = 6
# Facet wording names the actual documents each category holds (standard designations,
# datasheets, SPE/field papers, lifecycle-cost analyses): generic wording retrieves only
# academic papers, which left the standards/manufacturer/industry/commercial radar at zero.
_FACETS = (
    ("technical performance pressure temperature", "technical"),
    ("API 15S API 15SA ISO 14692 ISO 20144 DNV standards qualification", "standards"),
    ("manufacturer datasheet supplier production capacity UAE localization", "manufacturing"),
    ("lifecycle cost techno-economic analysis EIA World Bank commercial", "commercial"),
    ("risks limitations failure degradation", "risk"),
    ("SPE OnePetro field trial case study operator experience", "industry"),
)

# One targeted query per source category, for category coverage searches. Free/legal
# scholarly APIs only: these are keyword queries, never a paywall or licence bypass.
CATEGORY_QUERIES = {
    "academic": "technical performance pressure temperature corrosion",
    "standards": "API 15S API 15SA ISO 14692 ISO 20144 DNV ASTM qualification standard",
    "manufacturer": "manufacturer datasheet product specification supplier case study",
    "industry": "SPE OnePetro field trial case study operator experience deployment",
    "commercial": "lifecycle cost techno-economic analysis EIA World Bank market",
}

# Angle-specific wording the model is told to use, so its queries name the documents the
# angle's categories hold instead of generic topic words.
_ANGLE_QUERY_HINTS = {
    "technical": "technical performance, pressure/temperature limits and failure mechanisms",
    "standards": "named standards and qualification documents (API 15S, API 15SA, ISO 14692, "
                 "ISO 20144, DNV, ASTM) and their qualification requirements",
    "manufacturing": "manufacturer datasheets, product specifications, suppliers, production "
                     "capacity and UAE/local manufacturing and supply chain",
    "commercial": "cost and economics: lifecycle cost, techno-economic analysis, capex/opex, payback and market "
                  "data (EIA, World Bank, IEA)",
    "risk": "risks, limitations, failure modes and degradation",
    "industry": "SPE/OnePetro field trials, case studies and operator experience",
}
_FACET_BY_LABEL = {label: facet for facet, label in _FACETS}
_ANGLE_DESCRIPTIONS = {
    "core": "the core topic itself",
    "technical": "technical performance",
    "standards": "standards and qualification",
    "manufacturing": "manufacturing and supply",
    "commercial": "cost and economics",
    "risk": "risks and limitations",
    "industry": "field case studies",
}

# Which source categories each angle prefers when papers are picked (a light ordering weight
# only; the relevance filter itself is unchanged). "synthesis" reads findings, not papers.
_ANGLE_CATEGORIES = {
    "core": ("academic",),
    "technical": ("academic",),
    "standards": ("standards",),
    "manufacturing": ("manufacturer", "industry"),
    "commercial": ("commercial",),
    "risk": ("standards", "academic"),
    "industry": ("industry", "manufacturer"),
    "synthesis": (),
}


def wp_angles(title: str | None) -> list[str]:
    """The search angles for a work package, from its title. A decision package is synthesis
    (it reads the other packages' findings, it does not search papers). An unrecognised title
    gets the core topic plus the technical angle."""
    text = (title or "").lower()
    if "decision" in text:
        return ["synthesis"]
    if "literature" in text:
        return ["core", "technical"]
    if "supply chain" in text or "localization" in text or "localisation" in text:
        # UAE supply chain & localization: who can make/supply it locally, and what
        # local content costs and requires.
        return ["manufacturing", "commercial"]
    if "standards" in text and "qualification" in text:
        return ["standards", "risk"]
    if "risk" in text or "compliance" in text or "standards" in text or "qualification" in text:
        return ["standards", "risk"]
    if "manufacturing" in text or "supply" in text or "production" in text:
        return ["manufacturing", "industry"]
    if "commercial" in text or "cost" in text or "economic" in text or "payback" in text:
        return ["commercial"]
    if "technical" in text or "technology" in text or "engineering" in text:
        return ["technical", "risk"]
    return ["core", "technical"]


def preferred_categories(angles: list[str] | None) -> list[str]:
    """Source categories the given angles prefer, in angle order, without duplicates."""
    out: list[str] = []
    for angle in angles or []:
        for category in _ANGLE_CATEGORIES.get(angle, ()):
            if category not in out:
                out.append(category)
    return out


def _angle_labels(angles: list[str] | None) -> list[str] | None:
    """Facet labels to focus on, or None for every facet (the old behaviour). 'core' and
    'synthesis' are not facets: the core query is always first, and synthesis searches nothing."""
    if angles is None:
        return None
    return [a for a in angles if a in _FACET_BY_LABEL]


def deterministic_queries(topic: str, limit: int = MAX_QUERIES,
                          angles: list[str] | None = None) -> list[str]:
    base = search_query(topic)
    words = base.split()
    core = " ".join(words[:8]) if words else topic.strip()
    if not core:
        return []
    labels = _angle_labels(angles)
    facets = _FACETS if labels is None else tuple(
        (_FACET_BY_LABEL[label], label) for label in labels)
    queries = [core]
    for facet, _label in facets:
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
                           timeout_s: float = 60.0,
                           angles: list[str] | None = None,
                           context: str | None = None) -> list[str]:
    """Model-generated targeted queries with a deterministic fallback. Always returns >=1 query
    for a non-empty topic. With `angles`, the prompt and the fallback cover those angles only
    (the core query is always kept); with no usable angle (e.g. synthesis) the deterministic
    core query is returned without asking the model. `context` (findings from earlier work
    packages in a pipeline) is given to the model so its queries target what is still missing;
    the deterministic fallback ignores it, so the topic itself never drifts."""
    fallback = deterministic_queries(topic, limit, angles=angles)
    labels = _angle_labels(angles)
    if llm is None or not topic.strip() or labels == []:
        return fallback
    if labels is None:
        cover = ("Cover different angles where they fit the topic: "
                 + "; ".join(_ANGLE_QUERY_HINTS.values()) + ".")
    else:
        cover = ("Focus only on these angles: "
                 + "; ".join(_ANGLE_QUERY_HINTS.get(label, _ANGLE_DESCRIPTIONS[label])
                             for label in labels)
                 + ". Do not write queries about other angles.")
    system = ("You write literature search queries. Reply with a JSON array of short keyword search "
              "queries only, no other text.")
    prior = (f"Findings from earlier work packages (already known; target what they leave "
             f"open, do not repeat them):\n{context[:2000]}\n\n" if context and context.strip() else "")
    user = (f"Research topic: {topic[:600]}\n" + prior +
            f"Write up to {limit} different targeted keyword queries a researcher would run in "
            f"academic and technical databases for this topic. {cover} Each query: 3-10 "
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


def category_queries(topic: str, categories: list[str] | None = None) -> list[tuple[str, str]]:
    """One targeted query per source category: [(category, query)]. The core topic words
    lead, then the category's document wording, so a standards search asks for API 15S /
    ISO 14692 qualification documents rather than more academic papers. Pure."""
    base = search_query(topic)
    core = " ".join(base.split()[:8]) if base else topic.strip()
    if not core:
        return []
    wanted = [c for c in (categories or list(CATEGORY_QUERIES)) if c in CATEGORY_QUERIES]
    return [(category, f"{core} {CATEGORY_QUERIES[category]}") for category in wanted]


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
