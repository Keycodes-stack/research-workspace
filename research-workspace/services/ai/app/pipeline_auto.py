"""Auto pipeline: research every work package in order, then draft the decision report.

One server-side background task per run, so closing the browser does not stop it. Each
research work package goes through the existing evidence run (schedule_runs) and the pipeline
waits for that run to finish before starting the next; a package that fails or waits does not
stop the rest. Each package is given the top findings of the packages completed before it
(prior context), so its queries and analysis build on them. The Decision & Monitoring package
is not paper-researched: after the others, their findings are synthesised into a draft
decision report (monitoring.decide, never a plain Go) with a final judge document written by
Model A (fallback B, then a deterministic document), mentioning any package that did not
finish. A human still approves the draft.

Endpoints live under /projects/... so the gateway prefix rules already cover them.
"""
import asyncio
import json
import logging
import re
from datetime import datetime
from functools import partial
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, HTTPException

from fastapi import Body

from .access import project_for_user, project_with
from .auth import require_user
from .categories import CATEGORIES, category_progress
from .clients import get_pool
from .evidence import panel_model_labels, schedule_runs
from .governance import Meter, audit, check_budget
from .insights import (
    boundary_status, boundary_table, limitations_table, material_comparison_table,
    panel_comparison_rows, panel_comparison_table, recommendation_out,
)
from .monitoring import LIMITATIONS_NOTE, decide
from .queries import wp_angles
from .research_settings import load_project_llms
from .routes_tasks import STAGE_LABELS, insert_work_package, progress_steps
from .word_export import work_package_template

log = logging.getLogger(__name__)
router = APIRouter(tags=["pipeline-auto"])

# The standard six work packages, in pipeline order. The decision package runs last as
# synthesis, whatever code it was created with. Every brief references the exact project
# question, so each package's research question carries it.
RESEARCH_QUESTION = ("Can non-metallic provide a technically and commercially viable "
                     "alternative to carbon steel for corrosive flowline services, and can "
                     "they be manufactured completely within the UAE?")
_REFERENCE = f" Reference question: {RESEARCH_QUESTION}"
STANDARD_WORK_PACKAGES: tuple[tuple[str, str], ...] = (
    ("Literature & Technology Research",
     "Review the published literature on the project topic: what is known, what is contested, "
     "and where the evidence is thin." + _REFERENCE),
    ("Technical Feasibility",
     "Assess technical performance and feasibility, including operating conditions, limits, "
     "and the main technical risks." + _REFERENCE),
    ("Manufacturing Feasibility",
     "Assess manufacturing routes, production capacity, suppliers, and field and industry "
     "experience relevant to the project." + _REFERENCE),
    ("Commercial & Economic Analysis",
     "Assess cost, lifecycle economics, and commercial feasibility, including payback "
     "sensitivity." + _REFERENCE),
    ("Risk & Compliance Assessment",
     "Assess standards, qualification requirements, compliance, risks, limitations, and "
     "failure modes." + _REFERENCE),
    ("Decision & Monitoring",
     "Synthesise the findings from the other work packages into a decision recommendation, "
     "and monitor for new evidence that could change it." + _REFERENCE),
)

# The 8-package feasibility set: the standard six plus Standards & Qualification (WP3:
# API 15S/15SA, ISO 14692, DNV, ASTM qualification) and UAE Supply Chain & Localization
# (WP4: UAE manufacturing, suppliers and local-content supply chain), in pipeline order.
FEASIBILITY8_WORK_PACKAGES: tuple[tuple[str, str], ...] = (
    STANDARD_WORK_PACKAGES[0],
    STANDARD_WORK_PACKAGES[1],
    ("Standards & Qualification",
     "Assess the applicable standards and qualification requirements: API 15S and API 15SA, "
     "ISO 14692, ISO 20144, DNV and ASTM design, testing and qualification requirements, "
     "what passing them requires, and where public standards do not cover ADNOC "
     "specifications." + _REFERENCE),
    STANDARD_WORK_PACKAGES[2],
    ("UAE Supply Chain & Localization",
     "Assess UAE manufacturing and localization: local manufacturers and suppliers, "
     "production capacity within the UAE, raw-material and component supply chain, "
     "in-country value and localization requirements, and what would still need to be "
     "imported." + _REFERENCE),
    STANDARD_WORK_PACKAGES[3],
    STANDARD_WORK_PACKAGES[4],
    STANDARD_WORK_PACKAGES[5],
)

WORK_PACKAGE_TEMPLATES: dict[str, tuple[tuple[str, str], ...]] = {
    "feasibility6": STANDARD_WORK_PACKAGES,
    "feasibility8": FEASIBILITY8_WORK_PACKAGES,
}

_running: dict[UUID, asyncio.Task] = {}  # live pipeline jobs by pipeline id: strong references,
# so a running pipeline is never garbage-collected. Removed by the done callback.
_POLL_S = 2.0
_TERMINAL = ("complete", "failed", "waiting")
INTERRUPTED_ERROR = "The pipeline was interrupted. Run it again."
FAILED_ERROR = "The pipeline could not finish. Run it again."


def is_decision_wp(title: str | None) -> bool:
    return "decision" in (title or "").lower()


def plan_template(existing_titles: list[str],
                  template: str = "feasibility6") -> tuple[list[tuple[str, str]], list[str]]:
    """Which template packages to create and which already exist (title match is
    case-insensitive; the existing title is returned as stored). The template is
    "feasibility6" (the standard six) or "feasibility8" (six plus Standards &
    Qualification and UAE Supply Chain & Localization). Pure, for tests."""
    packages = WORK_PACKAGE_TEMPLATES.get(template)
    if packages is None:
        raise ValueError(f"unknown work package template: {template}")
    by_lower = {t.strip().lower(): t for t in existing_titles if t and t.strip()}
    to_create, existing = [], []
    for title, brief in packages:
        if title.lower() in by_lower:
            existing.append(by_lower[title.lower()])
        else:
            to_create.append((title, brief))
    return to_create, existing


def derive_step_status(title: str | None, run_status: str | None, *,
                       pipeline_status: str | None = None, is_current: bool = False,
                       has_decision_draft: bool = False,
                       run_started_at: datetime | None = None,
                       pipeline_started_at: datetime | None = None) -> str:
    """One step's status for the pipeline board. Pure, for tests.

    Research packages mirror their evidence run; while a pipeline is running, a package it
    has not reached yet is 'queued' even if an older run finished. The decision package is
    'synthesis' while the draft is being made and 'complete' once the draft exists."""
    if is_decision_wp(title):
        if has_decision_draft:
            return "complete"
        if pipeline_status == "running":
            return "synthesis" if is_current else "queued"
        if pipeline_status == "failed":
            return "failed" if is_current else "not_started"
        if pipeline_status == "complete":
            return "failed"  # a finished pipeline always leaves a draft; say so plainly
        return "not_started"
    if pipeline_status == "running" and not is_current:
        if run_status in ("queued", "running"):
            return run_status
        if (run_status in _TERMINAL and run_started_at is not None
                and pipeline_started_at is not None and run_started_at >= pipeline_started_at):
            return run_status  # this pipeline already ran it
        return "queued"
    if pipeline_status == "running" and is_current:
        return run_status if run_status in ("queued", "running", *_TERMINAL) else "running"
    return run_status or "not_started"


def build_decision_draft(items: list[dict], unread_signals: int,
                         incomplete: list[dict]) -> dict:
    """The draft decision report from whatever findings exist. Reuses monitoring.decide (so a
    plain Go is never produced without internal data/lab validation) and names every work
    package that did not finish, in the summary and as a risk. Pure, for tests."""
    recommendation, risks = decide(items, unread_signals)
    if incomplete:
        names = ", ".join(f"{p['title']} ({p['status']})" for p in incomplete)
        risks = [{"risk": "Work packages that did not finish", "severity": "high",
                  "detail": f"{names} did not finish; this draft uses only the findings that "
                            "exist and should be regenerated once they complete."}, *risks]
    verified = sum(1 for i in items if i.get("status") == "verified")
    confirmed = sum(1 for i in items if i.get("confirmed"))
    label = {"go": "Go", "conditional_go": "Conditional Go", "no_go": "No-Go"}[recommendation]
    summary = (f"{label} (draft, feasibility stage): {len(items)} finding(s), {verified} verified, "
               f"{confirmed} confirmed by both models, {unread_signals} unread monitoring signal(s). ")
    if incomplete:
        names = ", ".join(f"{p['title']} ({p['status']})" for p in incomplete)
        summary += f"Work package(s) that did not finish: {names}. "
    summary += LIMITATIONS_NOTE
    return {"recommendation": recommendation, "summary": summary, "risks": risks,
            "evidence_ids": [i["id"] for i in items]}


def format_prior_context(findings: list[dict], limit: int = 10) -> str | None:
    """Top findings from earlier completed packages, short lines for the next package's
    query generation and research question. None when there is nothing yet. Pure."""
    lines = []
    for f in findings[:limit]:
        claim = " ".join(str(f.get("claim_text") or "").split())[:220]
        if not claim:
            continue
        title = f.get("wp_title") or "Earlier package"
        lines.append(f"- [{title}] {claim}")
    return "\n".join(lines) if lines else None


_STAGE_RE = re.compile(r"^Step ([1-7])/7\b")


def derive_current_stage(status: str, messages: list[str] | None = None,
                         decision: bool = False) -> dict | None:
    """The step's current stage in the seven-stage flow: {stage, label} or None when it has
    not started. From the live progress lines when there are any, else from the status.
    Pure, for tests."""
    for message in reversed(messages or []):
        match = _STAGE_RE.match(message or "")
        if match:
            stage = int(match.group(1))
            return {"stage": stage, "label": STAGE_LABELS[stage]}
    if status == "complete":
        return {"stage": 7, "label": STAGE_LABELS[7]}
    if status == "synthesis":
        return {"stage": 6, "label": STAGE_LABELS[6]}
    if status in ("running", "queued") and not decision:
        return {"stage": 1, "label": STAGE_LABELS[1]}
    return None


def _evidence_index(items: list[dict]) -> str:
    """Deterministic evidence links for the final document: every finding with its
    Evidence number, id, and source link, whether or not the judge model cited them."""
    if not items:
        return "No evidence findings exist yet."
    lines = []
    for i in items:
        seq = i.get("seq")
        label = f"Evidence {seq:03d}" if isinstance(seq, int) else "Evidence"
        source = i.get("source_title") or "untitled source"
        link = f"https://doi.org/{i['doi']}" if i.get("doi") else i.get("source_url")
        claim = " ".join(str(i.get("claim_text") or "").split())[:180]
        lines.append(f"- {label} ({i['id']}): {claim} — {source}"
                     + (f" ({link})" if link else ""))
    return "\n".join(lines)


def _package_findings(items: list[dict], packages: list[dict],
                      title_words: tuple[str, ...]) -> list[dict]:
    """Findings from the packages whose title contains any of title_words."""
    titles = {wp.get("title") for wp in packages
              if any(w in (wp.get("title") or "").lower() for w in title_words)}
    return [i for i in items if i.get("wp_title") in titles]


def _findings_lines(found: list[dict], gap: str, limit: int = 8) -> str:
    if not found:
        return f"Evidence gap: {gap}"
    return "\n".join(
        f"- {' '.join(str(i.get('claim_text') or '').split())[:300]}" for i in found[:limit])


def deterministic_final_document(draft: dict, items: list[dict],
                                 packages: list[dict], incomplete: list[dict],
                                 comparison_rows: list[dict] | None = None,
                                 monitoring: dict | None = None) -> str:
    """The final document when no judge model answers: the deliverable-labelled sections,
    built only from the stored findings and the deterministic decision. Every section with
    no evidence says so as an evidence gap; a plain Go is never written. Pure, for tests."""
    label = {"go": "Go", "conditional_go": "Conditional Go",
             "no_go": "No-Go"}[draft["recommendation"]]
    by_package: dict[str, list[dict]] = {}
    for i in items:
        by_package.setdefault(i.get("wp_title") or "Work package", []).append(i)
    research = []
    for wp in packages:
        if is_decision_wp(wp.get("title")):
            continue
        found = by_package.get(wp.get("title"), [])
        research.append(f"### {wp.get('title')}")
        research.append(_findings_lines(
            found, "no findings recorded for this package yet."))
    manufacturing = _package_findings(
        items, packages, ("manufacturing", "supply chain", "localization", "localisation"))
    financial = _package_findings(items, packages, ("commercial", "economic", "financial"))
    risk_rows = "\n".join(
        f"| {r['risk']} | {r['severity']} | {str(r['detail']).replace('|', '/')} |"
        for r in draft["risks"]) or "| No risks recorded | — | — |"
    gaps = [row for row in boundary_status(items) if row["status"] == "evidence_gap"]
    gap_lines = "\n".join(f"- {row['label']}: {row['note']}" for row in gaps) or \
        "- No boundary parameter is completely without findings; weak parameters are " \
        "named in the boundary table above."
    incomplete_note = ""
    if incomplete:
        names = ", ".join(f"{p_['title']} ({p_['status']})" for p_ in incomplete)
        incomplete_note = (f"\nWork package(s) that did not finish: {names}. "
                           "Regenerate this document once they complete.\n")
    monitoring = monitoring or {}
    category_counts = monitoring.get("source_categories") or {}
    progress = category_progress(category_counts)
    target_lines = "\n".join(
        f"- {category}: {row['count']} source(s), target {row['min']}–{row['max']} "
        f"({row['status']})" for category, row in progress.items())
    return f"""# Final assessment (draft)

Recommendation: {label} (draft, human approval required)
{incomplete_note}
## Research report

{chr(10).join(research) if research else "Evidence gap: no work package findings exist yet."}

## Material comparison

{material_comparison_table(items)}

### Operating boundaries

{boundary_table(items)}

## Manufacturing assessment

{_findings_lines(manufacturing, "no manufacturing or UAE supply-chain findings recorded yet; local manufacture must not be assumed.")}

## Financial assessment

{_findings_lines(financial, "no commercial or lifecycle-cost findings recorded yet; commercial viability must not be assumed.")}

## Risk register

| Risk | Severity | Detail |
|---|---|---|
{risk_rows}

## Decision report

{label} (draft). {draft["summary"]}

### Panel of models comparison

{panel_comparison_table(comparison_rows or [])}

## Monitoring dashboard

Unread monitoring signal(s): {monitoring.get("unread_signals", 0)}. New evidence is flagged
for human review; monitoring never changes findings or this recommendation by itself.

Source-category progress against targets:

{target_lines}

## Limitations & evidence gaps

{LIMITATIONS_NOTE}

{limitations_table()}

### Evidence gaps

{gap_lines}

## Evidence index

{_evidence_index(items)}
"""


# ---- loading steps --------------------------------------------------------------------------------------------


async def _work_packages(pool, project_id: UUID) -> list[dict]:
    rows = await pool.fetch(
        """SELECT t.id AS task_id, w.code, w.title, r.status AS run_status,
                  COALESCE(r.papers_read, 0) AS papers_read, r.error AS run_error,
                  r.statement AS run_statement, r.started_at AS run_started_at,
                  r.models AS run_models, r.judge AS run_judge,
                  r.model_a AS run_model_a, r.model_b AS run_model_b,
                  r.disagreement AS run_disagreement,
                  (SELECT count(*) FROM evidence_items i WHERE i.task_id = t.id) AS findings
           FROM tasks t JOIN work_packages w ON w.id = t.work_package_id
           LEFT JOIN evidence_runs r ON r.task_id = t.id
           WHERE t.project_id = $1 AND t.kind = 'research'
           ORDER BY COALESCE(CAST(substring(w.code FROM 'WP-([0-9]+)$') AS INT), 999999),
                    t.created_at, t.id""", project_id)
    return [dict(r) for r in rows]


async def _latest_pipeline(pool, project_id: UUID) -> dict | None:
    row = await pool.fetchrow(
        """SELECT * FROM project_pipelines WHERE project_id = $1
           ORDER BY started_at DESC, id DESC LIMIT 1""", project_id)
    return dict(row) if row else None


def _pipeline_out(pipeline: dict | None) -> dict | None:
    if pipeline is None:
        return None
    iso = lambda v: v.isoformat() if isinstance(v, datetime) else v
    return {
        "id": str(pipeline["id"]),
        "status": pipeline["status"],
        "started_at": iso(pipeline.get("started_at")),
        "finished_at": iso(pipeline.get("finished_at")),
        "error": pipeline.get("error"),
        "current_task_id": str(pipeline["current_task_id"]) if pipeline.get("current_task_id") else None,
        "decision_report_id": (str(pipeline["decision_report_id"])
                               if pipeline.get("decision_report_id") else None),
    }


async def _steps(pool, project_id: UUID, pipeline: dict | None) -> list[dict]:
    packages = await _work_packages(pool, project_id)
    category_rows = await pool.fetch(
        """SELECT ts.task_id, s.category, count(*) AS n
           FROM task_sources ts JOIN sources s ON s.id = ts.source_id
           JOIN tasks t ON t.id = ts.task_id
           WHERE t.project_id = $1 GROUP BY ts.task_id, s.category""", project_id)
    categories: dict[str, dict[str, int]] = {}
    for r in category_rows:
        categories.setdefault(str(r["task_id"]), {c: 0 for c in CATEGORIES})[r["category"]] = r["n"]
    finding_rows = await pool.fetch(
        """SELECT task_id, claim_text, status, confirmed, found_by FROM evidence_items
           WHERE project_id = $1 ORDER BY seq""", project_id)
    findings_by_task: dict[str, list[dict]] = {}
    for r in finding_rows:
        findings_by_task.setdefault(str(r["task_id"]), []).append(dict(r))
    steps = []
    for wp in packages:
        status = derive_step_status(
            wp["title"], wp["run_status"],
            pipeline_status=pipeline["status"] if pipeline else None,
            is_current=bool(pipeline and pipeline.get("current_task_id") == wp["task_id"]),
            has_decision_draft=bool(pipeline and pipeline.get("decision_report_id")),
            run_started_at=wp["run_started_at"],
            pipeline_started_at=pipeline.get("started_at") if pipeline else None)
        error = None
        if status in ("failed", "waiting"):
            error = wp["run_error"] or (wp["run_statement"] if status == "waiting" else None)
        models = wp.get("run_models")
        if isinstance(models, str):
            try:
                models = json.loads(models)
            except ValueError:
                models = {}
        judge = wp.get("run_judge")
        if isinstance(judge, str):
            try:
                judge = json.loads(judge)
            except ValueError:
                judge = None
        decision = is_decision_wp(wp["title"])
        steps.append({
            "task_id": str(wp["task_id"]),
            "code": wp["code"],
            "title": wp["title"],
            "status": status,
            "papers_read": wp["papers_read"] or 0,
            "findings": wp["findings"] or 0,
            "error": error,
            "angles": wp_angles(wp["title"]),
            "categories": categories.get(str(wp["task_id"]), {c: 0 for c in CATEGORIES}),
            # Which models ran this package and what the judge concluded (evidence_runs).
            "models": models or {},
            "judge_statement": wp.get("run_statement") or (judge or {}).get("statement"),
            # The synthesis step carries the draft it produced (null on research steps).
            "decision_report_id": (str(pipeline["decision_report_id"])
                                   if decision and pipeline and pipeline.get("decision_report_id")
                                   else None),
            "current_stage": derive_current_stage(
                status, progress_steps(wp["task_id"]), decision=decision),
            # Panel-of-models comparison rows from this package's stored run
            # (model_a/model_b/disagreement), falling back to its findings.
            "comparison": panel_comparison_rows(
                {"model_a": wp.get("run_model_a"), "model_b": wp.get("run_model_b"),
                 "disagreement": wp.get("run_disagreement")},
                findings_by_task.get(str(wp["task_id"]), [])),
            "category_progress": category_progress(
                categories.get(str(wp["task_id"]), {})),
        })
    return steps


# ---- running --------------------------------------------------------------------------------------------------


async def sweep_pipelines(pool) -> None:
    """At start-up: a pipeline still marked running belonged to the previous process, so it is
    failed with a calm note, never left 'running' (which would block the next run with 409)."""
    await pool.execute(
        """UPDATE project_pipelines SET status='failed', error=$1, finished_at=now()
           WHERE status='running'""", INTERRUPTED_ERROR)


async def _wait_for_run(pool, task_id: UUID, poll_s: float = _POLL_S) -> tuple[str, str | None]:
    """Wait until a work package's evidence run reaches a terminal status. The run itself is
    bounded (evidence RUN_TIMEOUT_S, and the start-up sweep after a restart), so this ends."""
    while True:
        row = await pool.fetchrow(
            "SELECT status, error FROM evidence_runs WHERE task_id = $1", task_id)
        if row is None:
            return "failed", "The research run could not be found."
        if row["status"] in _TERMINAL:
            return row["status"], row["error"]
        await asyncio.sleep(poll_s)


async def _prior_context(pool, completed_task_ids: list[UUID]) -> str | None:
    """Top findings (max 10, short) from the packages this pipeline has completed so far:
    verified and both-model-confirmed first. Given to the next package's run."""
    if not completed_task_ids:
        return None
    rows = await pool.fetch(
        """SELECT i.claim_text, w.title AS wp_title
           FROM evidence_items i JOIN tasks t ON t.id = i.task_id
           LEFT JOIN work_packages w ON w.id = t.work_package_id
           WHERE i.task_id = ANY($1::uuid[])
           ORDER BY i.confirmed DESC, (i.status = 'verified') DESC, i.seq
           LIMIT 10""", completed_task_ids)
    return format_prior_context([dict(r) for r in rows])


def _unwrap_deliverables(text: str) -> str:
    """Models sometimes answer with a JSON object of deliverable sections instead of
    Markdown (live 30 Dec: {"deliverables": {"Research report": "## Research report..."}}).
    Unwrap it into the labelled Markdown sections; anything else passes through."""
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```(?:json)?\s*|\s*```$", "", stripped)
    if not stripped.startswith("{"):
        return text
    try:
        parsed = json.loads(stripped)
    except Exception:
        return text
    sections = parsed.get("deliverables") if isinstance(parsed, dict) else None
    if not isinstance(sections, dict) or not sections:
        # Or the sections at top level: {"Research report": "...", ...}
        sections = parsed if isinstance(parsed, dict) and parsed and all(
            isinstance(v, str) for v in parsed.values()) else None
    if not sections:
        return text
    parts = []
    for title, body in sections.items():
        body = str(body or "").strip()
        if not body:
            continue
        parts.append(body if body.startswith("#") else f"## {title}\n\n{body}")
    return "\n\n".join(parts) if parts else text


async def _judge_document(pool, project_id: UUID, user_id: UUID | None, draft: dict,
                          items: list[dict], packages: list[dict],
                          incomplete: list[dict],
                          comparison_rows: list[dict] | None = None,
                          monitoring: dict | None = None) -> tuple[str, str]:
    """The final judge document: Model A reads every package's findings and writes it;
    Model B is the fallback; if no model answers, the deterministic document is used.
    The deterministic recommendation is anchored in the header either way, evidence links
    and the limitations note are appended deterministically, and a model failure never
    fails the pipeline. Returns (document, model label or 'deterministic')."""
    fallback = deterministic_final_document(draft, items, packages, incomplete,
                                            comparison_rows=comparison_rows,
                                            monitoring=monitoring)
    try:
        llms, panel_used = await load_project_llms(pool, project_id)
        await check_budget(pool, project_id)
    except Exception:
        log.exception("judge document: no model available for project %s", project_id)
        return fallback, "deterministic"
    labels = panel_model_labels(panel_used)
    label = {"go": "Go", "conditional_go": "Conditional Go",
             "no_go": "No-Go"}[draft["recommendation"]]
    by_package: dict[str, list[dict]] = {}
    for i in items:
        by_package.setdefault(i.get("wp_title") or "Work package", []).append(i)
    sections = []
    for wp in packages:
        found = by_package.get(wp.get("title"), [])
        lines = [f"## {wp.get('code') or ''} {wp.get('title')} "
                 f"({len(found)} finding(s), papers read: {wp.get('papers_read') or 0})"]
        if wp.get("run_statement"):
            lines.append(f"Judge statement: {str(wp['run_statement'])[:400]}")
        for i in found[:12]:
            seq = i.get("seq")
            tag = f"Evidence {seq:03d}" if isinstance(seq, int) else "Evidence"
            lines.append(f"- [{tag}] ({i.get('status')}"
                         f"{', confirmed by both models' if i.get('confirmed') else ''}) "
                         f"{' '.join(str(i.get('claim_text') or '').split())[:300]}")
        if not found:
            lines.append("- No findings recorded.")
        sections.append("\n".join(lines))
    incomplete_note = ""
    if incomplete:
        names = ", ".join(f"{p_['title']} ({p_['status']})" for p_ in incomplete)
        incomplete_note = f"Work package(s) that did not finish: {names}. Say so plainly.\n"
    system = ("You are the judge model writing the final feasibility document for a research "
              "project. Use only the findings given; never invent results, figures, or "
              "sources. Cite findings by their Evidence number. If evidence for a point is "
              "missing, say it is missing.")
    user_text = (
        f"Reference question: {RESEARCH_QUESTION}\n"
        f"Deterministic recommendation (do not change it, and never write a plain Go): "
        f"{label} (draft, feasibility stage).\n{incomplete_note}\n"
        "Findings by work package:\n\n" + "\n\n".join(sections)[:14000] + "\n\n"
        "Write the final document in Markdown with exactly these deliverable-labelled "
        "sections:\n"
        "## Research report\n## Material comparison\n## Manufacturing assessment\n"
        "## Financial assessment\n## Risk register\n## Decision report\n"
        "## Monitoring dashboard\n"
        "The material comparison must cover technical performance, corrosion, "
        "cost/lifecycle, and manufacture within the UAE, only as far as the findings "
        "support each point; where evidence for a section or a side of the comparison "
        "is missing, write 'Evidence gap:' and say what is missing — never assume "
        "composite is better, and never write a plain Go. "
        "The decision report must state the deterministic recommendation above as a "
        "draft needing human approval.")
    meter = Meter(llms)
    body, used = None, "deterministic"
    for slot, llm in zip(("model_a", "model_b"), meter.llms):
        try:
            raw = await asyncio.wait_for(llm.complete(system, user_text), 180)
        except Exception:
            log.exception("judge document: %s failed for project %s", slot, project_id)
            continue
        text = _unwrap_deliverables((raw or "").strip())
        if len(text) >= 200:
            body, used = text, labels[slot]["label"]
            break
    try:
        await meter.record(pool, project_id, user_id or project_id, "pipeline_judge")
    except Exception:
        log.exception("could not record judge usage for project %s", project_id)
    if body is None:
        return fallback, "deterministic"
    # Deterministic appendices the model must not rewrite: the panel comparison, the
    # operating-boundary status, the limitations register and the evidence index.
    document = (f"# Final assessment (draft)\n\n"
                f"Recommendation: {label} (draft, human approval required)\n\n"
                f"{body}\n\n"
                f"### Panel of models comparison\n\n"
                f"{panel_comparison_table(comparison_rows or [])}\n\n"
                f"### Operating boundaries\n\n{boundary_table(items)}\n\n"
                f"## Limitations & evidence gaps\n\n{LIMITATIONS_NOTE}\n\n"
                f"{limitations_table()}\n\n"
                f"## Evidence index\n\n{_evidence_index(items)}\n")
    return document, used


async def generate_decision_draft(pool, project_id: UUID, incomplete: list[dict],
                                  packages: list[dict] | None = None,
                                  user_id: UUID | None = None) -> UUID:
    """Insert the draft decision report (status 'draft') from the project's findings,
    with the final judge document on it."""
    items = [dict(r) for r in await pool.fetch(
        """SELECT i.id, i.seq, i.status, i.confirmed, i.claim_text, i.quote, i.technology,
                  i.operating_conditions, i.limitations, i.found_by, i.source_title, i.doi,
                  i.source_url, w.title AS wp_title
           FROM evidence_items i JOIN tasks t ON t.id = i.task_id
           LEFT JOIN work_packages w ON w.id = t.work_package_id
           WHERE i.project_id = $1 ORDER BY i.seq""",
        project_id)]
    unread = await pool.fetchval(
        "SELECT count(*) FROM evidence_signals WHERE project_id = $1 AND status = 'unread'",
        project_id)
    draft = build_decision_draft(items, unread or 0, incomplete)
    if packages is None:
        packages = await _work_packages(pool, project_id)
    comparison_rows = []
    for wp in packages:
        if is_decision_wp(wp.get("title")):
            continue
        wp_items = [i for i in items if i.get("wp_title") == wp.get("title")]
        for row in panel_comparison_rows(
                {"model_a": wp.get("run_model_a"), "model_b": wp.get("run_model_b"),
                 "disagreement": wp.get("run_disagreement")}, wp_items):
            comparison_rows.append({"work_package": wp.get("title"), **row})
    category_rows = await pool.fetch(
        "SELECT category, count(*) AS n FROM sources WHERE project_id = $1 GROUP BY category",
        project_id)
    monitoring = {"unread_signals": unread or 0,
                  "source_categories": {r["category"]: r["n"] for r in category_rows}}
    document, document_model = await _judge_document(
        pool, project_id, user_id, draft, items, packages, incomplete,
        comparison_rows=comparison_rows, monitoring=monitoring)
    return await pool.fetchval(
        """INSERT INTO decision_reports
               (project_id, recommendation, summary, risks, evidence_ids,
                final_document, final_document_model)
           VALUES ($1, $2, $3, $4::jsonb, $5::uuid[], $6, $7) RETURNING id""",
        project_id, draft["recommendation"], draft["summary"],
        json.dumps(draft["risks"]), draft["evidence_ids"], document, document_model)


async def run_pipeline(pool, pipeline_id: UUID, project_id: UUID, user_id: UUID | None) -> None:
    """The sequential pipeline: research packages in code order, each given the top
    findings of the packages completed before it, then decision synthesis. One package
    failing (or waiting for sources) never stops the rest, and the draft is made from
    whatever findings exist."""
    try:
        packages = await _work_packages(pool, project_id)
        research = [p for p in packages if not is_decision_wp(p["title"])]
        decision = [p for p in packages if is_decision_wp(p["title"])]
        incomplete: list[dict] = []
        completed: list[UUID] = []
        for wp in research:
            await pool.execute(
                "UPDATE project_pipelines SET current_task_id = $2 WHERE id = $1",
                pipeline_id, wp["task_id"])
            try:
                # Sequential context: what the earlier packages in this run found.
                prior = await _prior_context(pool, completed)
                # If the package is already being researched by hand, schedule_runs leaves
                # that run alone (prior context cannot be injected into it) and we wait.
                await schedule_runs(pool, project_id, [wp["task_id"]], user_id,
                                    prior_context=prior)
                status, _error = await _wait_for_run(pool, wp["task_id"])
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("pipeline %s: work package %s failed to run", pipeline_id, wp["task_id"])
                status = "failed"
            if status == "complete":
                completed.append(wp["task_id"])
            else:
                incomplete.append({"title": wp["title"], "status": status})
        await pool.execute(
            "UPDATE project_pipelines SET current_task_id = $2 WHERE id = $1",
            pipeline_id, decision[0]["task_id"] if decision else None)
        # Fresh package rows for the judge: statements, papers read, findings as they now are.
        report_id = await generate_decision_draft(
            pool, project_id, incomplete,
            packages=await _work_packages(pool, project_id), user_id=user_id)
        await pool.execute(
            """UPDATE project_pipelines SET status='complete', finished_at=now(),
                      current_task_id=NULL, decision_report_id=$2, error=NULL
               WHERE id=$1""", pipeline_id, report_id)
        if user_id is not None:
            await audit(pool, project_id, user_id, "pipeline.complete", "project", project_id,
                        decision_report_id=str(report_id), incomplete=len(incomplete))
    except asyncio.CancelledError:
        try:
            await pool.execute(
                """UPDATE project_pipelines SET status='failed', error=$2, finished_at=now()
                   WHERE id=$1 AND status='running'""", pipeline_id, INTERRUPTED_ERROR)
        except Exception:
            pass
        raise
    except Exception:
        log.exception("pipeline %s failed", pipeline_id)
        try:
            await pool.execute(
                """UPDATE project_pipelines SET status='failed', error=$2, finished_at=now()
                   WHERE id=$1 AND status='running'""", pipeline_id, FAILED_ERROR)
        except Exception:
            log.exception("pipeline %s could not be marked failed", pipeline_id)

def _forget_pipeline(pipeline_id: UUID, job: asyncio.Task) -> None:
    if _running.get(pipeline_id) is job:
        del _running[pipeline_id]


# ---- API ------------------------------------------------------------------------------------------------------


@router.post("/projects/{project_id}/pipeline/run", status_code=202)
async def start_pipeline(project=Depends(project_with("researcher")),
                         user: UUID = Depends(require_user), pool=Depends(get_pool)):
    """Start the auto pipeline in the background. 409 (calm) when one is already running."""
    pid = project["id"]
    if not await _work_packages(pool, pid):
        raise HTTPException(409, "Add work packages first, then run the pipeline.")
    try:
        row = await pool.fetchrow(
            """INSERT INTO project_pipelines (project_id, status, started_by)
               VALUES ($1, 'running', $2) RETURNING *""", pid, user)
    except asyncpg.UniqueViolationError:
        raise HTTPException(
            409, "A pipeline is already running for this project. "
                 "Wait for it to finish, then run it again.") from None
    pipeline = dict(row)
    steps = await _steps(pool, pid, pipeline)
    job = asyncio.create_task(run_pipeline(pool, pipeline["id"], pid, user))
    _running[pipeline["id"]] = job
    job.add_done_callback(partial(_forget_pipeline, pipeline["id"]))
    await audit(pool, pid, user, "pipeline.start", "project", pid, pipeline_id=str(pipeline["id"]))
    return {"pipeline": _pipeline_out(pipeline), "steps": steps}


@router.get("/projects/{project_id}/pipeline/status")
async def pipeline_status(project=Depends(project_for_user), pool=Depends(get_pool)):
    """The latest pipeline (or null) and every work package as a step, in pipeline order,
    plus the current recommendation (GO / CONDITIONAL / NO-GO) for highlighting."""
    pid = project["id"]
    pipeline = await _latest_pipeline(pool, pid)
    report = await pool.fetchrow(
        """SELECT recommendation, status FROM decision_reports WHERE project_id = $1
           ORDER BY created_at DESC LIMIT 1""", pid)
    recommendation = recommendation_out(report["recommendation"] if report else None)
    if report:
        recommendation["status"] = report["status"]
    return {"pipeline": _pipeline_out(pipeline), "steps": await _steps(pool, pid, pipeline),
            "recommendation": recommendation}


@router.post("/projects/{project_id}/work-packages/template")
async def create_template_work_packages(body: dict | None = Body(default=None),
                                        project=Depends(project_with("researcher")),
                                        user: UUID = Depends(require_user), pool=Depends(get_pool)):
    """Create the chosen template's work packages that do not exist yet (idempotent: an
    existing title, in any casing, is never created twice). Body:
    {"template": "feasibility6" | "feasibility8"}; no body means feasibility6.
    Research is not started here."""
    template = (body or {}).get("template") or "feasibility6"
    if template not in WORK_PACKAGE_TEMPLATES:
        raise HTTPException(422, "template must be 'feasibility6' or 'feasibility8'.")
    pid = project["id"]
    created: list[tuple[str, UUID]] = []
    async with pool.acquire() as conn, conn.transaction():
        # One template call per project at a time, so two clicks cannot create duplicates.
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))", f"wp-template:{pid}")
        existing_titles = [r["title"] for r in await conn.fetch(
            "SELECT title FROM work_packages WHERE project_id = $1", pid)]
        to_create, existing = plan_template(existing_titles, template)
        for title, brief in to_create:
            tid, _wp_id, _code = await insert_work_package(
                conn, pid, title, brief, None, None, work_package_template(brief, title))
            created.append((title, tid))
    for title, tid in created:
        await audit(pool, pid, user, "task.create", "task", tid, title=title, source="wp_template")
    pipeline = await _latest_pipeline(pool, pid)
    return {"template": template,
            "created": [title for title, _tid in created], "existing": existing,
            "steps": await _steps(pool, pid, pipeline)}
