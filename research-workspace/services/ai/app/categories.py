"""Source categories: academic / standards / industry / manufacturer / commercial.

Classification is heuristic first (provider, host, venue, title keywords) so it works with no model
call and never blocks ingest. It labels what kind of evidence a source is; it does not judge quality.
"""
import re
from urllib.parse import urlparse

CATEGORIES = ("academic", "standards", "industry", "manufacturer", "commercial")

_STANDARDS = re.compile(
    r"\b(api (spec|rp|specification)|iso \d|dnv[- ](st|rp)|astm [a-z]\d|qualification (standard|requirement)|"
    r"design standard|recommended practice)(?![a-z])", re.I)
_MANUFACTURER = re.compile(
    r"\b(datasheet|data sheet|product (catalog|catalogue|specification)|manufacturer|supplier|"
    r"technical specification sheet|brochure)\b", re.I)
_COMMERCIAL = re.compile(
    r"\b(cost (estimate|analysis|comparison)|capex|opex|lifecycle cost|life-cycle cost|market (report|size|analysis)|"
    r"price|quotation|economic feasibility|payback)\b", re.I)
_INDUSTRY = re.compile(
    r"\b(case study|field (trial|performance|experience)|onepetro|spe-\d|conference proceedings|"
    r"industry (report|guideline)|operator experience|deployment)\b", re.I)

_HOST_CATEGORY = (
    (("api.org", "iso.org", "dnv.com", "astm.org", "bsigroup.com"), "standards"),
    (("onepetro.org", "spe.org", "energyinst.org"), "industry"),
    (("worldbank.org", "iea.org", "eia.gov", "imf.org"), "commercial"),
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
    # Abstract keywords only for the strongest signals, to avoid tagging ordinary papers as commercial
    # just because they mention cost once.
    if abstract and _STANDARDS.search(abstract[:600]):
        return "standards"
    return "academic"
