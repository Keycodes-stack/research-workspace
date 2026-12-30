"""Finding detail fields extracted from a verified claim and its quote.

Deterministic extraction only: technology names, operating conditions, and limitation wording that
actually appear in the claim/quote. Nothing is invented — a field stays None when the evidence does
not mention it. Confidence comes from how the claim was verified, not from the model.
"""
import re

_TECH = (
    (r"\bRTP\b|reinforced thermoplastic", "RTP (reinforced thermoplastic pipe)"),
    (r"\bGRE\b|glass[- ]reinforced epoxy|glass fibre reinforced|glass fiber reinforced", "GRE (glass-reinforced epoxy)"),
    (r"\bGRP\b|glass[- ]reinforced plastic", "GRP (glass-reinforced plastic)"),
    (r"\bTCP\b|thermoplastic composite pipe", "TCP (thermoplastic composite pipe)"),
    (r"composite pipe", "Composite pipe"),
    (r"carbon steel", "Carbon steel"),
    (r"non[- ]metallic", "Non-metallic pipe"),
)
_CONDITIONS = re.compile(
    r"(\d+(?:\.\d+)?\s?(?:bar|psi|mpa|kpa)|-?\d+(?:\.\d+)?\s?°\s?[cf]|\d+(?:\.\d+)?\s?(?:°c|degrees celsius)|"
    r"h2s|h₂s|co2|co₂|sour service|corrosive|flowline|upstream|offshore|onshore|"
    r"\d+(?:\.\d+)?\s?(?:inch|in\.|mm)\b[^.]{0,20}diameter|service life of \d+ years|\d+[- ]year (?:service )?life)",
    re.I)
_LIMITATION = re.compile(
    r"[^.]*(?:limitation|limited to|however|not suitable|unsuitable|degrad|failure|risk|uncertain|"
    r"further (?:testing|research|validation)|no (?:field|long-term) data)[^.]*\.", re.I)


def extract_finding_fields(claim_text: str, quote: str = "", *, confirmed: bool = False,
                           found_by: list | None = None, work_package_title: str | None = None) -> dict:
    text = f"{claim_text} {quote}".strip()
    techs = [label for pattern, label in _TECH if re.search(pattern, text, re.I)]
    conditions = []
    seen = set()
    for m in _CONDITIONS.finditer(text):
        value = re.sub(r"\s+", " ", m.group(0)).strip()
        if value.lower() not in seen:
            seen.add(value.lower())
            conditions.append(value)
    limitation = _LIMITATION.search(quote or claim_text)
    models = len(found_by or [])
    confidence = "high" if confirmed and models >= 2 else "medium" if confirmed or models >= 2 else "low"
    return {
        "technology": ", ".join(dict.fromkeys(techs)) or None,
        "operating_conditions": "; ".join(conditions[:6]) or None,
        "limitations": limitation.group(0).strip()[:400] if limitation else None,
        "relevance_note": (f"Evidence for work package: {work_package_title}" if work_package_title else None),
        "impact": None,
        "confidence": confidence,
    }
