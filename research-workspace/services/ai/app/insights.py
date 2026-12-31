"""Deterministic insight builders shared by the pipeline, monitoring and decision APIs.

Everything here is built only from stored data (evidence_runs model_a/model_b/judge/
disagreement records, evidence_items findings, sources): panel-of-models comparison rows,
the knowledge graph, operating-boundary evidence status, the material comparison table,
and the limitations register. Nothing is illustrative or invented — where the stored
evidence does not cover a point, the row says "Evidence gap" plainly.
"""
import json
import re

# ---- shared text helpers -----------------------------------------------------------------

_FAILURE_MECHANISMS = (
    (r"corros", "Corrosion"),
    (r"permeat", "Permeation"),
    (r"h2s|hydrogen sulfide|sour", "H2S / sour service"),
    (r"co2|carbon dioxide", "CO2 exposure"),
    (r"pressure|burst|collapse", "Pressure limits"),
    (r"temperature|thermal|heat", "Temperature limits"),
    (r"degrad|ageing|aging|uv|ultraviolet", "Degradation / ageing"),
    (r"fatigue|cyclic", "Fatigue"),
    (r"joint|fitting|connector|connection", "Joints & fittings"),
    (r"installation|spool|reel", "Installation"),
    (r"cost|capex|opex|lifecycle|payback|price", "Cost / lifecycle"),
    (r"manufactur|supplier|supply chain|locali[sz]|uae|emirates", "Manufacturing / localization"),
    (r"standard|qualification|api 15|iso \d|dnv|astm|certif", "Standards & qualification"),
    (r"diameter|inch|\bmm\b", "Diameter / size"),
    (r"service life|design life|lifetime|years of service", "Service life"),
    (r"failure|rupture|leak", "Failure modes"),
)


def topic_of(text: str, fallback: str = "Finding") -> str:
    """The topic / failure mechanism a claim is about, from its own wording."""
    lowered = (text or "").lower()
    for pattern, label in _FAILURE_MECHANISMS:
        if re.search(pattern, lowered):
            return label
    words = re.findall(r"[A-Za-z0-9][A-Za-z0-9\-/]*", text or "")
    return " ".join(words[:6]) or fallback


def _clean(text, limit: int = 400) -> str:
    return " ".join(str(text or "").split())[:limit]


def _as_dict(value) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except ValueError:
            return {}
    return {}


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) > 3}


# ---- panel of models comparison ----------------------------------------------------------

EVIDENCE_STATUSES = ("supported_by_both", "only_one", "contradictory", "unsupported")
_STATUS_ACTION = {
    "supported_by_both": "Verify sources",
    "only_one": "Verify sources",
    "contradictory": "Investigate",
    "unsupported": "Investigate",
}


def _row(topic: str, model_a: str, model_b: str, status: str, **extra) -> dict:
    return {"topic": topic, "model_a": _clean(model_a), "model_b": _clean(model_b),
            "evidence_status": status, "action": _STATUS_ACTION[status], **extra}


def _claims_of(record: dict) -> list[dict]:
    claims = record.get("claims") if isinstance(record, dict) else None
    return [c for c in claims or [] if isinstance(c, dict) and _clean(c.get("text"))]


def _same_claim(a: dict, b: dict) -> bool:
    """Two model claims state the same finding: they cite a shared passage, or their
    wording overlaps heavily."""
    chunks_a = {str(c) for c in a.get("chunk_ids") or []}
    chunks_b = {str(c) for c in b.get("chunk_ids") or []}
    words_a, words_b = _words(a.get("text") or ""), _words(b.get("text") or "")
    if chunks_a & chunks_b and words_a and words_b:
        overlap = len(words_a & words_b) / min(len(words_a), len(words_b))
        if overlap >= 0.35:
            return True
    if words_a and words_b:
        return len(words_a & words_b) / min(len(words_a), len(words_b)) >= 0.6
    return False


def panel_comparison_rows(run: dict | None, findings: list[dict] | None = None,
                          limit: int = 20) -> list[dict]:
    """Comparison rows for one work package from its stored evidence run.

    Sources, in order: the disagreement record's conflicts (contradictory), the two
    models' stored claims paired where they state the same finding (supported_by_both),
    verified claims only one model made (only_one), and claims that failed verification
    (unsupported). When a run stored no model records (older runs), rows fall back to the
    package's findings and their found_by/confirmed fields. Pure."""
    run = run or {}
    rows: list[dict] = []
    disagreement = _as_dict(run.get("disagreement"))
    conflict_texts: set[str] = set()
    for conflict in disagreement.get("conflicts") or []:
        if not isinstance(conflict, dict):
            continue
        pos_a = conflict.get("position_a") or {}
        pos_b = conflict.get("position_b") or {}
        text_a, text_b = _clean(pos_a.get("text")), _clean(pos_b.get("text"))
        if not text_a and not text_b:
            continue
        conflict_texts.update(t.lower() for t in (text_a, text_b) if t)
        rows.append(_row(_clean(conflict.get("topic")) or topic_of(text_a or text_b),
                         text_a, text_b, "contradictory",
                         explanation=_clean(conflict.get("explanation")) or None))

    claims_a = _claims_of(_as_dict(run.get("model_a")))
    claims_b = _claims_of(_as_dict(run.get("model_b")))
    if claims_a or claims_b:
        used_b: set[int] = set()
        for claim_a in claims_a:
            text_a = _clean(claim_a.get("text"))
            if text_a.lower() in conflict_texts:
                continue
            match = next((i for i, claim_b in enumerate(claims_b)
                          if i not in used_b and _same_claim(claim_a, claim_b)), None)
            if match is not None:
                used_b.add(match)
                claim_b = claims_b[match]
                verified = bool(claim_a.get("verified")) and bool(claim_b.get("verified"))
                rows.append(_row(topic_of(text_a), text_a, claim_b.get("text"),
                                 "supported_by_both" if verified else "unsupported"))
            elif claim_a.get("verified"):
                rows.append(_row(topic_of(text_a), text_a, "", "only_one"))
            else:
                rows.append(_row(topic_of(text_a), text_a, "", "unsupported"))
        for i, claim_b in enumerate(claims_b):
            if i in used_b:
                continue
            text_b = _clean(claim_b.get("text"))
            if text_b.lower() in conflict_texts:
                continue
            rows.append(_row(topic_of(text_b), "", text_b,
                             "only_one" if claim_b.get("verified") else "unsupported"))
        return rows[:limit]

    # No stored model records: the findings themselves carry found_by/confirmed.
    for finding in findings or []:
        claim = _clean(finding.get("claim_text"))
        if not claim:
            continue
        found_by = [str(m) for m in finding.get("found_by") or []]
        if finding.get("confirmed") or {"model_a", "model_b"} <= set(found_by):
            rows.append(_row(topic_of(claim), claim, claim, "supported_by_both"))
        elif "model_a" in found_by:
            rows.append(_row(topic_of(claim), claim, "", "only_one"))
        elif "model_b" in found_by:
            rows.append(_row(topic_of(claim), "", claim, "only_one"))
        else:
            rows.append(_row(topic_of(claim), "", "", "unsupported"))
        rows[-1]["finding"] = claim
    return rows[:limit]


def panel_comparison_table(rows: list[dict]) -> str:
    """The comparison rows as a Markdown table for the final document."""
    if not rows:
        return ("Evidence gap: no independent-review comparison data is stored yet "
                "(no work package run has recorded review claims yet).")
    lines = ["| Topic / failure mechanism | First review | Second review | Evidence status | Action |",
             "|---|---|---|---|---|"]
    for row in rows:
        cell = lambda v: _clean(v, 240).replace("|", "/") or "—"
        lines.append(f"| {cell(row.get('topic'))} | {cell(row.get('model_a'))} | "
                     f"{cell(row.get('model_b'))} | {cell(row.get('evidence_status'))} | "
                     f"{cell(row.get('action'))} |")
    return "\n".join(lines)


# ---- operating boundaries & material comparison ------------------------------------------

BOUNDARY_PARAMETERS = (
    ("pressure", "Pressure", r"\b\d+(?:\.\d+)?\s?(bar|psi|mpa|kpa)\b|pressure (rating|limit|class)|operating pressure|design pressure|burst pressure"),
    ("temperature", "Temperature", r"-?\d+(?:\.\d+)?\s?(°\s?[cf]|degrees celsius|degc)\b|temperature (limit|range|rating)|operating temperature|design temperature"),
    ("fluid_composition", "Fluid composition", r"fluid composition|produced water|crude|hydrocarbon|multiphase|water cut|gas[- ]oil|chemical composition"),
    ("h2s_co2", "H2S / CO2", r"h2s|hydrogen sulfide|h₂s|co2|carbon dioxide|co₂|sour service|sour gas|acid gas"),
    ("diameter", "Diameter", r"\b\d+(?:\.\d+)?\s?(inch|in\.|mm|dn)\b[^.]{0,30}diameter|diameter[^.]{0,30}\b\d|nominal (bore|diameter)"),
    ("service_life", "Service life", r"service life|design life|\d+[- ]year (service |design )?life|lifetime|long[- ]term (performance|durability)"),
    ("standards", "Standards", r"api 15s|api 15sa|iso 14692|iso 20144|dnv|astm|qualification|type approval|standard"),
    ("uae_infrastructure", "UAE infrastructure", r"\buae\b|emirates|abu dhabi|dubai|local (manufactur|supplier|content)|in[- ]country|supply chain"),
)

_COMPOSITE = re.compile(r"non[- ]metallic|composite|rtp|gre|grp|tcp|thermoplastic|glass[- ]reinforced", re.I)
_CARBON_STEEL = re.compile(r"carbon steel|\bsteel\b", re.I)


def _finding_text(finding: dict) -> str:
    return " ".join(str(finding.get(k) or "") for k in
                    ("claim_text", "quote", "operating_conditions", "limitations", "technology"))


def _evidence_ref(finding: dict) -> str:
    seq = finding.get("seq")
    return f"Evidence {seq:03d}" if isinstance(seq, int) else "Evidence"


def boundary_status(findings: list[dict]) -> list[dict]:
    """Evidence status per operating-boundary parameter, from the actual findings.
    A parameter no finding covers is an explicit evidence gap; composite is never
    assumed better than carbon steel. Pure."""
    out = []
    for key, label, pattern in BOUNDARY_PARAMETERS:
        regex = re.compile(pattern, re.I)
        hits = [f for f in findings if regex.search(_finding_text(f))]
        verified = [f for f in hits if f.get("status") == "verified"]
        confirmed = [f for f in verified if f.get("confirmed")]
        if confirmed:
            status = "evidence_found"
        elif verified:
            status = "evidence_found_single_model"
        elif hits:
            status = "weak_evidence"
        else:
            status = "evidence_gap"
        examples = [{"evidence": _evidence_ref(f), "claim": _clean(f.get("claim_text"), 240),
                     "status": f.get("status"), "confirmed": bool(f.get("confirmed"))}
                    for f in (confirmed or verified or hits)[:3]]
        out.append({
            "parameter": key, "label": label, "status": status,
            "findings": len(hits), "verified": len(verified), "confirmed": len(confirmed),
            "examples": examples,
            "note": ("Evidence gap: no finding covers this parameter yet; it must not be "
                     "assumed." if status == "evidence_gap" else
                     "Only unverified findings cover this parameter." if status == "weak_evidence"
                     else "Covered by stored findings; see examples."),
        })
    return out


def boundary_table(findings: list[dict]) -> str:
    lines = ["| Boundary parameter | Evidence status | Findings | What the evidence says |",
             "|---|---|---|---|"]
    for row in boundary_status(findings):
        example = row["examples"][0] if row["examples"] else None
        says = (f"{example['evidence']}: {example['claim']}" if example
                else "Evidence gap — no finding covers this parameter yet.")
        lines.append(f"| {row['label']} | {row['status']} | {row['findings']} "
                     f"({row['verified']} verified, {row['confirmed']} independently corroborated) | "
                     f"{says.replace('|', '/')} |")
    lines.append("")
    lines.append("Composite/non-metallic is not assumed better than carbon steel on any "
                 "parameter: a parameter with no finding is an evidence gap, not an advantage.")
    return "\n".join(lines)


_MATERIAL_CRITERIA = (
    ("Corrosion resistance", r"corros"),
    ("Pressure capability", r"pressure|burst|bar\b|psi|mpa"),
    ("Temperature capability", r"temperature|thermal|°\s?c|degrees"),
    ("H2S / CO2 (sour service)", r"h2s|sour|co2|carbon dioxide"),
    ("Diameter / size range", r"diameter|inch|\bmm\b|nominal bore"),
    ("Service life", r"service life|design life|lifetime|\d+[- ]year"),
    ("Standards & qualification", r"api 15|iso \d|dnv|astm|qualification|standard"),
    ("UAE manufacture & supply", r"\buae\b|emirates|local manufactur|supplier|supply chain|locali[sz]"),
    ("Lifecycle cost", r"cost|capex|opex|lifecycle|payback|price"),
    ("Failure modes & limitations", r"failure|degrad|limitation|rupture|leak|permeat"),
)


def material_comparison(findings: list[dict]) -> list[dict]:
    """Criterion-by-criterion composite vs carbon steel, only as far as findings go.
    A side with no finding is an explicit evidence gap. Pure."""
    rows = []
    for criterion, pattern in _MATERIAL_CRITERIA:
        regex = re.compile(pattern, re.I)
        relevant = [f for f in findings if regex.search(_finding_text(f))]
        composite = [f for f in relevant if _COMPOSITE.search(_finding_text(f))]
        steel = [f for f in relevant if _CARBON_STEEL.search(_finding_text(f))]

        def cell(items: list[dict]) -> str:
            if not items:
                return "Evidence gap: no finding covers this side yet."
            best = sorted(items, key=lambda f: (bool(f.get("confirmed")),
                                                f.get("status") == "verified"), reverse=True)[0]
            return f"{_evidence_ref(best)}: {_clean(best.get('claim_text'), 260)}"

        rows.append({
            "criterion": criterion,
            "non_metallic": cell(composite),
            "carbon_steel": cell(steel),
            "non_metallic_findings": len(composite),
            "carbon_steel_findings": len(steel),
            "status": ("evidence_gap" if not composite and not steel else
                       "partial" if not composite or not steel else "evidence_found"),
        })
    return rows


def material_comparison_table(findings: list[dict]) -> str:
    lines = ["| Criterion | Non-metallic / composite evidence | Carbon steel evidence | Status |",
             "|---|---|---|---|"]
    for row in material_comparison(findings):
        lines.append(f"| {row['criterion']} | {row['non_metallic'].replace('|', '/')} | "
                     f"{row['carbon_steel'].replace('|', '/')} | {row['status']} |")
    return "\n".join(lines)


# ---- limitations register ----------------------------------------------------------------

# The challenges from the limitations assessment, with what the system already does about
# each and what honestly remains. Severity is the document's own rating.
LIMITATION_CHALLENGES = (
    {"challenge": "Paywalled papers", "severity": "high",
     "why": "We cannot retrieve every full paper through APIs.",
     "system_did": "Searches only free/legal scholarly APIs (OpenAlex, Europe PMC, Crossref, "
                   "Semantic Scholar, Unpaywall) and reads open-access full text or the "
                   "abstract; a paywalled paper is never fetched around its paywall.",
     "remaining": "Findings resting on an abstract only are weaker; full-text access to "
                  "paywalled papers needs a subscription or the paper uploaded by the team."},
    {"challenge": "Standards licensing", "severity": "high",
     "why": "We cannot freely download and redistribute standards.",
     "system_did": "Targets named standards (API 15S/15SA, ISO 14692/20144, DNV, ASTM) in "
                   "search and classification, and cites them by designation from public "
                   "metadata and papers that discuss them.",
     "remaining": "The standards' full text is licensed: clause-level qualification checks "
                  "need licensed copies supplied by the team."},
    {"challenge": "Missing technical data", "severity": "high",
     "why": "Manufacturers may not publish pressure, temperature and sour-service test results.",
     "system_did": "Searches manufacturer datasheets and case studies as their own source "
                   "category and reports each operating-boundary parameter's evidence "
                   "status, with gaps named instead of filled.",
     "remaining": "Unpublished test data stays missing until manufacturers or lab/field "
                  "testing supply it; no parameter is assumed."},
    {"challenge": "Different testing conditions", "severity": "high",
     "why": "Results from different studies may not be comparable.",
     "system_did": "Findings keep their operating conditions and limitations wording, and "
                   "the panel comparison flags contradictory claims for investigation "
                   "instead of averaging them.",
     "remaining": "Cross-study comparability still needs a human engineering judgement "
                  "per parameter; the system does not normalise test conditions."},
    {"challenge": "Limited ADNOC specifications", "severity": "high",
     "why": "Public international standards do not necessarily cover all ADNOC requirements.",
     "system_did": "States the feasibility-stage limitation on every decision document and "
                   "never produces a plain Go without internal data/lab validation.",
     "remaining": "ADNOC/ADRIC internal specifications are not in the system; qualification "
                  "against them needs authorized internal data."},
    {"challenge": "API rate limits", "severity": "medium",
     "why": "Large-scale discovery may require throttling or paid plans.",
     "system_did": "Batches targeted queries across several free providers, dedupes before "
                   "ingest, retries busy models with pauses, and keeps working from stored "
                   "sources when a search fails.",
     "remaining": "Very large discovery runs can still hit free-tier limits and slow down; "
                  "paid plans are a budget decision."},
    {"challenge": "Duplicate research", "severity": "medium",
     "why": "The same paper may appear across multiple databases.",
     "system_did": "Dedupes across providers and against stored sources by DOI and "
                   "normalised title before ingest, so one paper is stored and counted once.",
     "remaining": "The same study published under different titles/DOIs can still appear "
                  "twice; near-duplicate detection beyond title/DOI is not built."},
    {"challenge": "Outdated standards", "severity": "medium",
     "why": "Old editions may lead to incorrect qualification conclusions.",
     "system_did": "Keeps each source's year and venue visible and classifies standards "
                   "separately so their edition age can be checked.",
     "remaining": "The system does not track which edition of a standard is current; a "
                  "human must confirm the edition before relying on it."},
    {"challenge": "Manufacturer bias", "severity": "medium",
     "why": "Product performance claims may not have independent verification.",
     "system_did": "Labels manufacturer sources as their own category, and a finding is "
                   "only confirmed when both independent reviews verify it against quoted passages; "
                   "single-review findings stay pending.",
     "remaining": "Manufacturer claims still need independent test evidence before they "
                  "can carry a qualification decision."},
)


def limitations_table() -> str:
    lines = ["| Challenge | Severity | Why it matters | What the system did | What remains |",
             "|---|---|---|---|---|"]
    for row in LIMITATION_CHALLENGES:
        cell = lambda v: _clean(v, 320).replace("|", "/")
        lines.append(f"| {row['challenge']} | {row['severity']} | {cell(row['why'])} | "
                     f"{cell(row['system_did'])} | {cell(row['remaining'])} |")
    return "\n".join(lines)


# ---- knowledge graph ---------------------------------------------------------------------

_TECHNOLOGIES = (
    (r"\brtp\b|reinforced thermoplastic", "RTP (reinforced thermoplastic pipe)"),
    (r"\bgre\b|glass[- ]reinforced epoxy", "GRE (glass-reinforced epoxy)"),
    (r"\bgrp\b|glass[- ]reinforced plastic", "GRP (glass-reinforced plastic)"),
    (r"\btcp\b|thermoplastic composite pipe", "TCP (thermoplastic composite pipe)"),
    (r"composite pipe", "Composite pipe"),
    (r"non[- ]metallic", "Non-metallic pipe"),
    (r"carbon steel", "Carbon steel"),
    (r"\bhdpe\b|high[- ]density polyethylene", "HDPE"),
    (r"\bpeek\b", "PEEK"),
    (r"aramid|kevlar", "Aramid fibre"),
    (r"carbon fibre|carbon fiber", "Carbon fibre"),
    (r"glass fibre|glass fiber", "Glass fibre"),
)


def technologies_in(text: str) -> list[str]:
    return [label for pattern, label in _TECHNOLOGIES if re.search(pattern, text or "", re.I)]


def knowledge_graph(sources: list[dict], findings: list[dict],
                    work_packages: list[dict] | None = None) -> dict:
    """Linked entities from what the project actually holds: materials/technologies,
    studies/sources, manufacturers (manufacturer-category sources), findings and work
    packages, with the edges between them. Pure."""
    nodes: dict[str, dict] = {}
    edges: list[dict] = []
    seen_edges: set[tuple[str, str, str]] = set()

    def node(node_id: str, node_type: str, label: str, **extra) -> str:
        if node_id not in nodes:
            nodes[node_id] = {"id": node_id, "type": node_type,
                              "label": _clean(label, 160) or node_id, **extra}
        return node_id

    def edge(source: str, target: str, edge_type: str) -> None:
        key = (source, target, edge_type)
        if source != target and key not in seen_edges:
            seen_edges.add(key)
            edges.append({"source": source, "target": target, "type": edge_type})

    def technology_nodes(text: str) -> list[str]:
        return [node(f"technology:{label}", "technology", label)
                for label in technologies_in(text)]

    for wp in work_packages or []:
        title = _clean(wp.get("title"))
        if title:
            node(f"work_package:{title}", "work_package", title, code=wp.get("code"))

    for source in sources or []:
        sid = str(source.get("id") or source.get("doi") or _clean(source.get("title"), 80))
        if not sid:
            continue
        category = source.get("category") or "academic"
        is_manufacturer = category == "manufacturer"
        label = source.get("venue") if is_manufacturer and source.get("venue") else source.get("title")
        node_id = node(f"{'manufacturer' if is_manufacturer else 'source'}:{sid}",
                       "manufacturer" if is_manufacturer else "source", label or sid,
                       category=category, year=source.get("year"), doi=source.get("doi"),
                       url=source.get("source_url") or source.get("url"),
                       title=_clean(source.get("title"), 200) or None)
        text = " ".join(str(source.get(k) or "") for k in ("title", "abstract", "venue"))
        for tech_id in technology_nodes(text):
            edge(node_id, tech_id, "mentions")

    for finding in findings or []:
        fid = str(finding.get("id") or _evidence_ref(finding))
        claim = _clean(finding.get("claim_text"), 200)
        node_id = node(f"finding:{fid}", "finding", claim or fid,
                       status=finding.get("status"), confirmed=bool(finding.get("confirmed")),
                       evidence=_evidence_ref(finding))
        source_id = finding.get("source_id")
        if source_id:
            for prefix in ("source", "manufacturer"):
                candidate = f"{prefix}:{source_id}"
                if candidate in nodes:
                    edge(node_id, candidate, "cites")
                    break
        text = _finding_text(finding)
        tech_labels = [t.strip() for t in str(finding.get("technology") or "").split(",") if t.strip()]
        for label in tech_labels:
            edge(node_id, node(f"technology:{label}", "technology", label), "about")
        for tech_id in technology_nodes(text):
            edge(node_id, tech_id, "about")
        wp_title = _clean(finding.get("wp_title") or finding.get("work_package_title"))
        if wp_title:
            edge(node_id, node(f"work_package:{wp_title}", "work_package", wp_title),
                 "found_in")

    counts: dict[str, int] = {}
    for entry in nodes.values():
        counts[entry["type"]] = counts.get(entry["type"], 0) + 1
    return {"nodes": list(nodes.values()), "edges": edges, "counts": counts}


# ---- recommendation ----------------------------------------------------------------------

RECOMMENDATION_LABELS = {"go": "Go", "conditional_go": "Conditional Go", "no_go": "No-Go"}


def recommendation_out(value: str | None) -> dict:
    """The current recommendation in one clear shape for highlighting: the value, its
    label, and every option with which one is current. A plain Go is never produced by
    the deterministic decision without internal data/lab validation. Pure."""
    current = value if value in RECOMMENDATION_LABELS else None
    return {
        "value": current,
        "label": RECOMMENDATION_LABELS.get(current),
        "options": [{"value": key, "label": label, "current": key == current}
                    for key, label in RECOMMENDATION_LABELS.items()],
        "draft": True,
        "note": ("Draft, feasibility stage: human approval required. A plain Go needs "
                 "authorized internal data and laboratory/field validation."),
    }
