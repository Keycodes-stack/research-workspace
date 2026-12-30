"""Source categories: academic / standards / industry / manufacturer / commercial.

Classification is heuristic first (provider, host, venue, title keywords) so it works with no model
call and never blocks ingest. It labels what kind of evidence a source is; it does not judge quality.

The heuristics name the actual standards, venues and document kinds a feasibility study looks for
(API 15S/15SA, ISO 14692/20144, DNV, ASTM; SPE/OnePetro field papers; manufacturer datasheets;
techno-economic and lifecycle-cost work), because generic wording ("standards qualification")
almost never appears in a real title and every such source used to fall through to "academic",
which left the standards/manufacturer/industry/commercial radar axes at zero.
"""
import re
from urllib.parse import urlparse

CATEGORIES = ("academic", "standards", "industry", "manufacturer", "commercial")

# Per-category source-count targets for a feasibility project (min, max). The monitoring
# overview/dashboard report progress against these; they are targets, not quotas that
# lower the relevance bar to fill.
SOURCE_TARGETS: dict[str, dict[str, int]] = {
    "academic": {"min": 30, "max": 50},
    "standards": {"min": 8, "max": 15},
    "industry": {"min": 10, "max": 15},
    "manufacturer": {"min": 5, "max": 10},
    "commercial": {"min": 5, "max": 10},
}


def category_progress(counts: dict | None) -> dict[str, dict]:
    """Per-category count vs target: {category: {count, min, max, status, remaining_to_min}}.
    Status is below / within / above the target range. Pure, for tests."""
    counts = counts or {}
    out: dict[str, dict] = {}
    for category in CATEGORIES:
        target = SOURCE_TARGETS[category]
        count = int(counts.get(category) or 0)
        status = "below" if count < target["min"] else "above" if count > target["max"] else "within"
        out[category] = {
            "count": count,
            "min": target["min"],
            "max": target["max"],
            "status": status,
            "remaining_to_min": max(0, target["min"] - count),
        }
    return out


# Explicit standard designations: API 15S / 15SA / 15HR / 15LE, ISO 14692 / 20144 / 11295,
# DNV-ST-F101 / DNV-RP-F119, ASTM D2996, NORSOK, ASME B31.3, BS EN ..., and the document
# kinds standards bodies publish.
_STANDARDS = re.compile(
    r"\b(api (spec|rp|specification|15s|15sa|15hr|15le|5l|6a)|iso \d{3,5}|dnv[- ](st|rp|gl|os)|"
    r"astm [a-z]\d|norsok|asme b31|bs en \d|en \d{4,5}|"
    r"qualification (standard|requirement|testing|test|programme|program)|"
    r"design standard|recommended practice|standard practice|"
    r"(standard|standards) (for|on) (the )?(design|qualification|testing|manufacture)|"
    r"type approval|certification (standard|requirement))(?![a-z])", re.I)
_MANUFACTURER = re.compile(
    r"\b(datasheet|data sheet|product (catalog|catalogue|specification|guide|range)|manufacturer|"
    r"supplier|vendor|technical specification sheet|brochure|installation (guide|manual)|"
    r"operating manual|product manual|technical manual|product data|"
    r"(manufacturer|supplier|vendor) (case study|data|information|experience))\b", re.I)
_COMMERCIAL = re.compile(
    r"\b(cost (estimate|analysis|comparison|benefit)|capex|opex|lifecycle cost|life[- ]cycle cost|"
    r"life cycle (cost|assessment|analysis)|techno[- ]economic|total cost of ownership|"
    r"market (report|size|analysis|forecast|outlook)|price (index|forecast|analysis)|quotation|"
    r"economic (feasibility|analysis|evaluation)|payback|net present value|in[- ]country value|"
    r"locali[sz]ation (cost|economics|value|requirement))\b", re.I)
_INDUSTRY = re.compile(
    r"\b(case study|field (trial|performance|experience|test|application|deployment)|onepetro|"
    r"spe[- ]\d|society of petroleum engineers|offshore technology conference|otc[- ]\d|"
    r"conference proceedings|industry (report|guideline|experience)|operator experience|"
    r"deployment|pilot (trial|project|installation)|lessons learned|"
    r"field (installation|operation|operations)|in service experience)\b", re.I)

_HOST_CATEGORY = (
    (("api.org", "iso.org", "dnv.com", "astm.org", "bsigroup.com", "asme.org",
      "norsok.no", "standards.org"), "standards"),
    (("onepetro.org", "spe.org", "energyinst.org", "offshoretechnology.com"), "industry"),
    (("worldbank.org", "iea.org", "eia.gov", "imf.org", "oecd.org"), "commercial"),
)

# Venue wording that identifies the kind of source even when the title is generic.
_VENUE_CATEGORY = (
    (re.compile(r"\b(spe|society of petroleum engineers|onepetro|offshore technology conference|"
                r"abu dhabi international petroleum|adipec)\b", re.I), "industry"),
    (re.compile(r"\b(standards|standardization|standardisation)\b", re.I), "standards"),
)


def classify_source(title: str = "", venue: str | None = None, url: str | None = None,
                    abstract: str | None = None, provider: str | None = None) -> str:
    host = (urlparse(url).hostname or "").lower() if url else ""
    for hosts, category in _HOST_CATEGORY:
        if any(host == h or host.endswith("." + h) for h in hosts):
            return category
    text = " ".join(x for x in (title, venue or "") if x)
    if _STANDARDS.search(text):
        return "standards"
    if _MANUFACTURER.search(text):
        return "manufacturer"
    if _COMMERCIAL.search(text):
        return "commercial"
    if _INDUSTRY.search(text):
        return "industry"
    for pattern, category in _VENUE_CATEGORY:
        if venue and pattern.search(venue):
            return category
    # Abstract keywords only for the strongest signals, to avoid tagging ordinary papers as
    # commercial just because they mention cost once. A named standard designation, a
    # datasheet, a techno-economic analysis, or an SPE/field-trial framing in the opening
    # of the abstract is a strong signal.
    if abstract:
        opening = abstract[:800]
        if _STANDARDS.search(opening):
            return "standards"
        if re.search(r"\b(datasheet|data sheet|manufacturer'?s (data|specification))\b", opening, re.I):
            return "manufacturer"
        if re.search(r"\b(techno[- ]economic|lifecycle cost|life[- ]cycle cost)\b", opening, re.I):
            return "commercial"
        if re.search(r"\b(field trial|field experience|case study of|operator experience)\b",
                     opening, re.I):
            return "industry"
    return "academic"
