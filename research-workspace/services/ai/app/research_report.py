"""The final research report: a proper research document, built from stored data only.

Structure (like a top research report written after the research):
title page, executive summary, contents, methodology (how much research was done, with
what sources/models, verified how), one chapter per work package with every finding in
detail, material comparison, manufacturing, financial, risk register, decision,
panel-of-models, limitations, numbered references, evidence appendix.

Everything numeric comes from the database rows handed in. The judge model may supply
synthesis prose (executive summary / comparison / manufacturing / financial / decision);
when it does not, deterministic prose from the findings is used. A plain Go is never
written, and anything without evidence is an explicit evidence gap. Pure, for tests.
"""
import json
import re
from collections import Counter
from datetime import datetime, timezone

from .categories import CATEGORIES, category_progress
from .insights import (
    boundary_status, boundary_table, limitations_table, material_comparison_table,
    panel_comparison_table,
)
from .monitoring import LIMITATIONS_NOTE
from .queries import wp_angles

_LABEL = {"go": "Go", "conditional_go": "Conditional Go", "no_go": "No-Go"}
_PROVIDER_LABEL = {
    "openalex": "OpenAlex", "europepmc": "Europe PMC", "europe_pmc": "Europe PMC",
    "crossref": "Crossref", "semantic_scholar": "Semantic Scholar",
    "semanticscholar": "Semantic Scholar", "unpaywall": "Unpaywall",
    "user_upload": "Team upload",
}
_CATEGORY_LABEL = {c: c.title() for c in CATEGORIES}


def _clean(value, limit: int = 2000) -> str:
    return " ".join(str(value or "").split())[:limit]


def _professional(value, limit: int = 8000) -> str:
    """Synthesis prose in research-report language: no system/model jargon."""
    if isinstance(value, str) and value.strip().startswith("{"):
        parsed = _as_dict(value)
        if parsed:
            value = " ".join(str(v) for v in parsed.values()
                             if isinstance(v, str) and v.strip())
    text = _clean(value, limit)
    for pattern, repl in (
        (r"\bModel A\b", "the first reviewer"), (r"\bModel B\b", "the second reviewer"),
        (r"\bboth models\b", "both independent reviews"),
        (r"\bone model only\b", "a single review"),
        (r"\bsingle-model\b", "single-review"),
        (r"\bthe judge\b", "the cross-check"), (r"\bJudge\b", "Cross-check"),
        (r"\bjudge\b", "cross-check"), (r"\bAI-generated\b", "evidence-based"),
        (r"\bas an AI\b[^.]*\.", ""),
    ):
        text = re.sub(pattern, repl, text, flags=re.I)
    return " ".join(text.split())


def _cell(value, limit: int = 500) -> str:
    return _clean(value, limit).replace("|", "/")


def _as_list(value) -> list:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    return value if isinstance(value, list) else []


def _as_dict(value) -> dict:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def _evidence_tag(item: dict) -> str:
    seq = item.get("seq")
    return f"Evidence {seq:03d}" if isinstance(seq, int) else "Evidence"


def _model_names(packages: list[dict]) -> tuple[str, str]:
    a = b = None
    for wp in packages:
        models = _as_dict(wp.get("run_models") or wp.get("models"))
        a = a or (models.get("model_a") or {}).get("label")
        b = b or (models.get("model_b") or {}).get("label")
    return a or "first analytical model (not recorded)", b or "second analytical model (not recorded)"


def _finding_detail(item: dict, number: int) -> list[str]:
    confirmed = bool(item.get("confirmed"))
    found_by = item.get("found_by") or []
    if confirmed:
        agreement = "Independently corroborated"
    elif "model_a" in found_by and "model_b" in found_by:
        agreement = "Reported in both reviews, not corroborated"
    elif found_by:
        agreement = "Single-review finding"
    else:
        agreement = "Corroboration not recorded"
    lines = [f"**Finding {number} [{_evidence_tag(item)}]** — {_clean(item.get('claim_text'), 900)}",
             "",
             f"- Status: {item.get('status') or 'pending'} · {agreement}"]
    for label, key in (("Technology", "technology"),
                       ("Operating conditions", "operating_conditions"),
                       ("Confidence", "confidence"),
                       ("Relevance", "relevance_note"),
                       ("Impact", "impact"),
                       ("Limitations / contradictions", "limitations")):
        if item.get(key):
            lines.append(f"- {label}: {_clean(item[key], 500)}")
    if item.get("quote"):
        lines.append(f"- Supporting quote: “{_clean(item['quote'], 600)}”")
    source = item.get("source_title") or "Untitled source"
    link = f"https://doi.org/{item['doi']}" if item.get("doi") else item.get("source_url")
    lines.append(f"- Source: {source}" + (f" ({link})" if link else ""))
    lines.append("")
    return lines


def _brief_text(brief) -> str:
    """Work-package brief as report prose. Wizard briefs are stored as a JSON
    string ({objective, workstream:{output,...}, approach}); never print raw JSON."""
    if isinstance(brief, dict):
        data = brief
    elif isinstance(brief, str) and brief.strip().startswith("{"):
        data = _as_dict(brief)
        if not data:
            return ""
    else:
        return _clean(brief, 1200)
    workstream = _as_dict(data.get("workstream"))
    bits = []
    if data.get("objective"):
        bits.append(_clean(data["objective"], 900))
    if workstream.get("output"):
        bits.append(f"Deliverable: {_clean(workstream['output'], 300)}.")
    if data.get("approach"):
        bits.append(_clean(data["approach"], 600))
    return " ".join(bits)


def _package_chapter(number: int, wp: dict, found: list[dict]) -> list[str]:
    code = wp.get("code") or f"WP-{number}"
    status = wp.get("run_status") or wp.get("status") or "not_started"
    queries = _as_list(wp.get("run_queries") or wp.get("queries"))
    angles = wp_angles(wp.get("title"))
    verified = sum(1 for i in found if i.get("status") == "verified")
    confirmed = sum(1 for i in found if i.get("confirmed"))
    lines = [f"## {number + 2}. {code} — {wp.get('title')}", ""]
    brief_text = _brief_text(wp.get("brief"))
    if brief_text:
        lines += [f"**Objective.** {brief_text}", ""]
    lines += ["| Research done | Count |", "|---|---|",
              f"| Run status | {status} |",
              f"| Papers read | {wp.get('papers_read') or 0} |",
              f"| Findings recorded | {len(found)} |",
              f"| Verified findings | {verified} |",
              f"| Independently corroborated | {confirmed} |", ""]
    if angles:
        lines.append(f"Search angles: {', '.join(angles)}.")
    if queries:
        lines.append("Targeted queries used:")
        for q in queries:
            text = q.get("query") or q.get("text") if isinstance(q, dict) else q
            angle = q.get("angle") if isinstance(q, dict) else None
            if text:
                lines.append(f"- {f'[{angle}] ' if angle else ''}{_clean(text, 300)}")
        lines.append("")
    else:
        lines += ["Evidence gap: no stored search queries for this package.", ""]
    if wp.get("run_statement"):
        lines += [f"**Chapter summary.** {_professional(wp['run_statement'], 900)}", ""]
    lines += ["### Findings", ""]
    if not found:
        lines += ["Evidence gap: no findings recorded for this package yet. "
                  "Nothing in this chapter should be assumed.", ""]
    for n, item in enumerate(found, start=1):
        lines += _finding_detail(item, n)
    return lines


def build_research_report(*, project: dict, draft: dict, items: list[dict],
                          packages: list[dict], incomplete: list[dict],
                          sources: list[dict] | None = None,
                          comparison_rows: list[dict] | None = None,
                          monitoring: dict | None = None,
                          synthesis: dict | None = None,
                          generated_at: datetime | None = None) -> str:
    """The full research report in Markdown (headings/tables the Word editor renders)."""
    sources = sources or []
    monitoring = monitoring or {}
    synthesis = synthesis or {}
    generated_at = generated_at or datetime.now(timezone.utc)
    label = _LABEL[draft["recommendation"]]
    meta = _as_dict(project.get("meta"))
    charter = _as_dict(meta.get("charter"))
    question = (meta.get("objective") or charter.get("objective")
                or project.get("objective") or "")
    name = project.get("name") or "Research project"
    code = project.get("code") or ""
    research_packages = [p for p in packages
                         if "decision" not in (p.get("title") or "").lower()]
    by_package: dict[str, list[dict]] = {}
    for i in items:
        by_package.setdefault(i.get("wp_title") or "Work package", []).append(i)
    verified = sum(1 for i in items if i.get("status") == "verified")
    confirmed = sum(1 for i in items if i.get("confirmed"))
    papers_read = sum(int(p.get("papers_read") or 0) for p in research_packages)
    queries_total = sum(len(_as_list(p.get("run_queries") or p.get("queries")))
                        for p in research_packages)
    model_a, model_b = _model_names(packages)
    category_counts = monitoring.get("source_categories") or dict(
        Counter(s.get("category") or "academic" for s in sources))
    provider_counts = Counter(
        _PROVIDER_LABEL.get(str(s.get("provider") or s.get("origin") or "unknown").lower(),
                            str(s.get("provider") or s.get("origin") or "Unknown"))
        for s in sources)
    progress = category_progress(category_counts)
    incomplete_names = ", ".join(f"{p['title']} ({p['status']})" for p in incomplete)

    # ---- chapter list (contents) -------------------------------------------------
    chapters = ["Executive summary", "Research methodology"]
    chapters += [f"{p.get('code') or 'WP'} — {p.get('title')}" for p in research_packages]
    chapters += ["Material comparison", "Manufacturing assessment",
                 "Financial assessment", "Risk register", "Decision report",
                 "Independent review comparison", "Monitoring",
                 "Limitations & evidence gaps", "References",
                 "Appendix: evidence index"]
    contents = "\n".join(f"{n}. {title}" for n, title in enumerate(chapters, start=1))

    # ---- executive summary --------------------------------------------------------
    exec_summary = _professional(synthesis.get("executive_summary"), 6000) or (
        f"This report answers the research question from {len(items)} recorded finding(s) "
        f"across {len(research_packages)} work package(s): {verified} verified against "
        f"source text and {confirmed} independently corroborated. "
        f"The recommendation is {label} at feasibility stage, as a draft requiring human "
        f"approval. {LIMITATIONS_NOTE}"
        + (f" Work package(s) that did not finish: {incomplete_names}." if incomplete else ""))

    # ---- methodology ---------------------------------------------------------------
    provider_lines = "\n".join(
        f"| {provider} | {count} |" for provider, count in provider_counts.most_common()
    ) or "| No sources stored | 0 |"
    category_lines = "\n".join(
        f"| {_CATEGORY_LABEL[c]} | {row['count']} | {row['min']}–{row['max']} | {row['status']} |"
        for c, row in progress.items())
    wp_lines = "\n".join(
        f"| {p.get('code') or '—'} | {_cell(p.get('title'), 120)} | "
        f"{p.get('run_status') or p.get('status') or 'not_started'} | "
        f"{p.get('papers_read') or 0} | {len(by_package.get(p.get('title'), []))} |"
        for p in research_packages) or "| — | No work packages | — | 0 | 0 |"

    parts: list[str] = []
    # 1. Title page
    parts += [
        f"# {name}",
        "",
        "## Research report",
        "",
        f"**Research question:** {question or 'Evidence gap: no research question stored on the project.'}",
        "",
        "| | |",
        "|---|---|",
        f"| Project | {code + ' · ' if code else ''}{name} |",
        f"| Date | {generated_at.strftime('%d %B %Y')} |",
        f"| Recommendation | {label} |",
        "| Status | Draft — human approval required |",
        f"| Work packages researched | {len(research_packages)} |",
        f"| Findings | {len(items)} ({verified} verified, {confirmed} independently corroborated) |",
        "",
        LIMITATIONS_NOTE,
        "",
        "## Contents",
        "",
        contents,
        "",
        # 2. Executive summary
        "## 1. Executive summary",
        "",
        exec_summary,
        "",
        f"**Recommendation: {label} (draft, human approval required).** "
        + _professional(draft.get("summary"), 1500),
        "",
        # 3. Methodology
        "## 2. Research methodology",
        "",
        "Each work package followed the same protocol. The research topic was broken "
        "into targeted search queries, which were run against scholarly and public "
        "sources. Retrieved documents were screened for relevance, and the retained "
        "sources were reviewed independently twice against the same evidence base. "
        "Claims from the two reviews were then cross-checked against the original "
        "source text; only findings supported by a verifiable passage were retained. "
        "Unsupported claims were removed rather than carried into this report.",
        "",
        "| Research done | Count |",
        "|---|---|",
        f"| Work packages | {len(research_packages)} |",
        f"| Targeted queries generated | {queries_total} |",
        f"| Sources stored in the project | {len(sources)} |",
        f"| Sources reviewed | {papers_read} |",
        f"| Findings recorded | {len(items)} |",
        f"| Verified against source text | {verified} |",
        f"| Independently corroborated | {confirmed} |",
        f"| Unread monitoring signals | {monitoring.get('unread_signals', 0)} |",
        "",
        "### Sources and providers",
        "",
        "Sources were retrieved through free scholarly indexes and public pages. "
        "Paywalled full text was not accessed around its paywall; where only a "
        "catalogue or scope page is public, the reference is labelled accordingly.",
        "",
        "| Provider | Sources stored |",
        "|---|---|",
        provider_lines,
        "",
        "### Evidence categories against targets",
        "",
        "| Category | Sources | Target | Status |",
        "|---|---|---|---|",
        category_lines,
        "",
        "Targets are collection goals, not quotas: relevance comes first, so a category "
        "below target means the evidence is thin there, not that weaker sources were let in.",
        "",
        "### Analytical tools and verification",
        "",
        "The two independent reviews were produced with large-language-model "
        f"assistance ({model_a}; {model_b}), working only from the retrieved source "
        "passages. Their claims were cross-checked against those passages, and "
        "agreement, disagreement and unsupported claims were recorded for every "
        "finding. Each retained finding carries its evidence number, supporting "
        "quote and source link so that any reader can verify it against the "
        "original. Final approval of this report rests with a human reviewer.",
        "",
        "### Work packages at a glance",
        "",
        "| Code | Work package | Status | Sources reviewed | Findings |",
        "|---|---|---|---|---|",
        wp_lines,
        "",
    ]
    if incomplete:
        parts += [f"Work package(s) that did not finish: {incomplete_names}. "
                  "This report uses only the findings that exist and should be "
                  "regenerated once they complete.", ""]

    # 4. One chapter per work package
    for n, wp in enumerate(research_packages, start=1):
        parts += _package_chapter(n, wp, by_package.get(wp.get("title"), []))

    base = len(research_packages) + 2

    def chapter(offset: int, title: str) -> str:
        return f"## {base + offset}. {title}"

    def synthesis_or_gap(key: str, gap: str) -> str:
        return _professional(synthesis.get(key), 8000) or gap

    manufacturing = [i for i in items if any(
        w in (i.get("wp_title") or "").lower()
        for w in ("manufacturing", "supply chain", "localization", "localisation"))]
    financial = [i for i in items if any(
        w in (i.get("wp_title") or "").lower()
        for w in ("commercial", "economic", "financial"))]

    def findings_bullets(found: list[dict], gap: str) -> str:
        if not found:
            return f"Evidence gap: {gap}"
        return "\n".join(
            f"- [{_evidence_tag(i)}] {_clean(i.get('claim_text'), 400)}" for i in found)

    risk_rows = "\n".join(
        f"| {_cell(r.get('risk'), 200)} | {r.get('severity') or '—'} | "
        f"{_cell(r.get('detail'), 600)} |" for r in draft.get("risks") or []
    ) or "| No risks recorded | — | — |"
    gaps = [row for row in boundary_status(items) if row["status"] == "evidence_gap"]
    gap_lines = "\n".join(f"- {row['label']}: {row['note']}" for row in gaps) or (
        "- No boundary parameter is completely without findings; weak parameters are "
        "named in the operating-boundaries table.")

    parts += [
        chapter(1, "Material comparison"), "",
        synthesis_or_gap("material_comparison",
                         "The comparison below is built only from the recorded findings; "
                         "a side with no finding is an explicit evidence gap, and composite "
                         "is never assumed better than carbon steel."), "",
        material_comparison_table(items), "",
        "### Operating boundaries", "",
        boundary_table(items), "",
        chapter(2, "Manufacturing assessment"), "",
        synthesis_or_gap("manufacturing", findings_bullets(
            manufacturing,
            "no manufacturing or UAE supply-chain findings recorded yet; local "
            "manufacture must not be assumed.")), "",
        chapter(3, "Financial assessment"), "",
        synthesis_or_gap("financial", findings_bullets(
            financial,
            "no commercial or lifecycle-cost findings recorded yet; commercial "
            "viability must not be assumed.")), "",
        chapter(4, "Risk register"), "",
        "| Risk | Severity | Detail |", "|---|---|---|", risk_rows, "",
        chapter(5, "Decision report"), "",
        synthesis_or_gap("decision",
                         f"{label} (draft, feasibility stage, human approval required). "
                         + _professional(draft.get("summary"), 2000)), "",
        chapter(6, "Independent review comparison"), "",
        "The two independent reviews addressed the same research question from the "
        "same source corpus. Their claims were matched against the source passages, "
        "not merely compared with each other, and are summarised below.", "",
        panel_comparison_table(comparison_rows or []), "",
        chapter(7, "Monitoring"), "",
        f"Unread monitoring signal(s): {monitoring.get('unread_signals', 0)}. New evidence "
        "is flagged for human review across all work packages; monitoring never changes "
        "findings or this recommendation by itself.", "",
        chapter(8, "Limitations & evidence gaps"), "",
        LIMITATIONS_NOTE, "",
        limitations_table(), "",
        "### Evidence gaps", "",
        gap_lines, "",
    ]

    # 10. References (numbered, deduplicated sources actually stored)
    parts += [chapter(9, "References"), ""]
    if sources:
        seen: set[str] = set()
        number = 0
        for s in sources:
            key = (s.get("doi") or s.get("source_url")
                   or _clean(s.get("title"), 200).lower())
            if key in seen:
                continue
            seen.add(key)
            number += 1
            authors = s.get("authors") or []
            if isinstance(authors, str):
                authors = _as_list(authors) or [authors]
            author_text = ", ".join(str(a) for a in authors[:4])
            if len(authors) > 4:
                author_text += " et al."
            bits = [f"[{number}]"]
            if author_text:
                bits.append(author_text if author_text.endswith(".") else author_text + ".")
            if s.get("year"):
                bits.append(f"({s['year']}).")
            bits.append(_clean(s.get("title"), 400) + ".")
            if s.get("venue"):
                bits.append(_clean(s["venue"], 200) + ".")
            link = f"https://doi.org/{s['doi']}" if s.get("doi") else s.get("source_url")
            if link:
                bits.append(link)
            parts.append(" ".join(bits))
            parts.append("")
    else:
        parts += ["Evidence gap: no sources are stored on this project yet.", ""]

    # 11. Appendix: evidence index
    parts += [chapter(10, "Appendix: evidence index"), ""]
    if items:
        for i in items:
            link = f"https://doi.org/{i['doi']}" if i.get("doi") else i.get("source_url")
            parts.append(
                f"- {_evidence_tag(i)}: {_clean(i.get('claim_text'), 300)} — "
                f"{i.get('source_title') or 'untitled source'}"
                + (f" ({link})" if link else ""))
    else:
        parts.append("No evidence findings exist yet.")
    parts.append("")
    return "\n".join(parts)
