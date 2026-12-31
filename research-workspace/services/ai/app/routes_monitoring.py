"""Monitoring signals, dashboard, and decision report endpoints (project-scoped)."""
import json
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .access import check_role, project_for_user, role_in
from .auth import require_user
from .clients import get_pool
from .deps import get_embedder, get_llms
from .categories import SOURCE_TARGETS, category_progress
from .insights import (
    LIMITATION_CHALLENGES, boundary_status, knowledge_graph, panel_comparison_rows,
    recommendation_out,
)
from .monitoring import LIMITATIONS_NOTE, check_project, decide, ensure_settings

router = APIRouter(tags=["monitoring"])


def _out(row) -> dict:
    d = dict(row)
    for k, v in list(d.items()):
        if isinstance(v, UUID):
            d[k] = str(v)
        elif isinstance(v, datetime):
            d[k] = v.isoformat()
        elif isinstance(v, list):
            d[k] = [str(x) if isinstance(x, UUID) else x for x in v]
        elif isinstance(v, str) and k in ("risks", "assessment"):
            try:
                d[k] = json.loads(v)
            except ValueError:
                pass
    if "recommendation" in d:
        # Decision report: the final judge document is always present as a key
        # (null until a pipeline synthesis writes it).
        d.setdefault("final_document", None)
        d.setdefault("final_document_model", None)
    return d


_SECTION_KEYS = {
    "executive summary": "executive_summary",
    "research methodology": "methodology",
    "references": "references",
    "research report": "research_report",
    "material comparison": "material_comparison",
    "independent review comparison": "model_comparison_section",
    "panel of models comparison": "model_comparison_section",
    "composite vs carbon steel comparison": "material_comparison",
    "manufacturing assessment": "manufacturing",
    "manufacturing": "manufacturing",
    "financial assessment": "financial",
    "financial": "financial",
    "risk register": "risk_register",
    "risks": "risk_register",
    "decision report": "decision",
    "decision": "decision",
    "recommendation": "decision",
    "monitoring dashboard": "monitoring",
    "monitoring": "monitoring",
    "limitations & evidence gaps": "limitations",
    "limitations": "limitations",
    "evidence index": "evidence_index",
    "evidence": "evidence_index",
    "feasibility": "research_report",
}


def parse_final_document(text: str | None) -> dict:
    """The stored final document (Markdown) as labelled deliverable sections, so the
    frontend renders research_report / material_comparison / manufacturing / financial /
    risk_register / decision / monitoring / limitations / evidence_index directly.
    Unknown sections are kept under "sections". Pure."""
    import re
    sections: dict[str, str] = {}
    extra: list[dict] = []
    if not text:
        return sections
    parts = re.split(r"(?m)^##\s+", text)
    for part in parts[1:]:
        heading, _, body = part.partition("\n")
        # Research-report chapters are numbered ("9. Material comparison",
        # "15. Appendix: evidence index"); strip the number for the key lookup.
        plain = re.sub(r"^\d+\.\s+", "", heading.strip().lower())
        plain = plain.replace("appendix: ", "")
        key = _SECTION_KEYS.get(plain)
        if key and key not in sections:
            sections[key] = body.strip()
        elif heading.strip():
            extra.append({"title": heading.strip(), "body": body.strip()})
    if extra:
        sections["sections"] = extra
    return sections


async def _panel_rows(pool, pid) -> list[dict]:
    """Panel-of-models comparison rows for every work package, from stored runs."""
    runs = await pool.fetch(
        """SELECT t.id AS task_id, w.code, w.title, r.model_a, r.model_b, r.disagreement,
                  r.statement
           FROM tasks t JOIN work_packages w ON w.id = t.work_package_id
           LEFT JOIN evidence_runs r ON r.task_id = t.id
           WHERE t.project_id = $1 AND t.kind = 'research'
           ORDER BY COALESCE(CAST(substring(w.code FROM 'WP-([0-9]+)$') AS INT), 999999),
                    t.created_at""", pid)
    items = await pool.fetch(
        """SELECT task_id, claim_text, status, confirmed, found_by FROM evidence_items
           WHERE project_id = $1 ORDER BY seq""", pid)
    by_task: dict[str, list[dict]] = {}
    for item in items:
        by_task.setdefault(str(item["task_id"]), []).append(dict(item))
    rows = []
    for run in runs:
        for row in panel_comparison_rows(dict(run), by_task.get(str(run["task_id"]), [])):
            rows.append({"work_package": run["title"], "code": run["code"], **row})
    return rows


async def _final_document_out(pool, pid, report: dict | None) -> dict | None:
    """The final document as an object: labelled sections parsed from the stored
    Markdown, the recommendation, and the panel-of-models comparison rows."""
    if report is None:
        return None
    document = parse_final_document(report.get("final_document"))
    document["recommendation"] = report.get("recommendation")
    document["model_comparison"] = await _panel_rows(pool, pid)
    document.setdefault("limitations", LIMITATIONS_NOTE)
    return document


class SettingsIn(BaseModel):
    enabled: bool | None = None
    interval_hours: int | None = Field(default=None, ge=1, le=720)


class SignalStatusIn(BaseModel):
    status: str = Field(pattern="^(read|dismissed|unread)$")



@router.get("/monitoring/overview")
async def monitoring_overview(user: UUID = Depends(require_user), pool=Depends(get_pool)):
    """All-projects signals for the global Signals & Monitoring page.

    Only projects the caller is a member of are included, and every signal
    stays labelled with its own project (no cross-project mixing)."""
    projects = await pool.fetch(
        """SELECT p.id, p.name, p.slug,
                  count(s.id) FILTER (WHERE s.status='unread') AS unread,
                  count(s.id) AS total,
                  pm.enabled, pm.interval_hours, pm.last_checked_at, pm.next_check_at,
                  dr.recommendation AS recommendation
           FROM projects p
           JOIN project_members m ON m.project_id = p.id AND m.user_id = $1
           LEFT JOIN evidence_signals s ON s.project_id = p.id
           LEFT JOIN project_monitoring pm ON pm.project_id = p.id
           LEFT JOIN LATERAL (SELECT recommendation FROM decision_reports
                              WHERE project_id = p.id
                              ORDER BY created_at DESC LIMIT 1) dr ON TRUE
           GROUP BY p.id, p.name, p.slug, pm.enabled, pm.interval_hours,
                    pm.last_checked_at, pm.next_check_at, dr.recommendation
           ORDER BY unread DESC, p.name""", user)
    signals = await pool.fetch(
        """SELECT s.*, p.name AS project_name, p.slug AS project_slug
           FROM evidence_signals s
           JOIN projects p ON p.id = s.project_id
           JOIN project_members m ON m.project_id = p.id AND m.user_id = $1
           ORDER BY (s.status='unread') DESC, s.created_at DESC LIMIT 200""", user)
    radar_rows = await pool.fetch(
        """SELECT s.project_id, s.category, s.angle, count(*) AS n,
                  count(*) FILTER (WHERE s.status='unread') AS unread,
                  avg(s.strength) AS strength
           FROM evidence_signals s
           JOIN project_members m ON m.project_id = s.project_id AND m.user_id = $1
           GROUP BY s.project_id, s.category, s.angle""", user)
    source_rows = await pool.fetch(
        """SELECT src.project_id, src.category, count(*) AS n FROM sources src
           JOIN project_members m ON m.project_id = src.project_id AND m.user_id = $1
           GROUP BY src.project_id, src.category""", user)
    day_rows = await pool.fetch(
        """SELECT s.project_id, date_trunc('day', s.created_at)::date AS day, count(*) AS n
           FROM evidence_signals s
           JOIN project_members m ON m.project_id = s.project_id AND m.user_id = $1
           WHERE s.created_at > now() - interval '14 days'
           GROUP BY s.project_id, day ORDER BY day""", user)
    gate_rows = await pool.fetch(
        """SELECT g.project_id, g.gate_name, g.target_date, g.status FROM decision_gates g
           JOIN project_members m ON m.project_id = g.project_id AND m.user_id = $1
           WHERE g.status = 'Pending' ORDER BY g.target_date NULLS LAST""", user)
    radar: dict[str, dict] = {}
    for r in radar_rows:
        entry = radar.setdefault(str(r["project_id"]),
                                 {"categories": {}, "angles": {}, "by_day": [], "sources": {}})
        if r["category"]:
            c = entry["categories"].setdefault(r["category"], {"n": 0, "unread": 0})
            c["n"] += r["n"]; c["unread"] += r["unread"]
        if r["angle"]:
            entry["angles"][r["angle"]] = entry["angles"].get(r["angle"], 0) + r["n"]
    for r in source_rows:
        entry = radar.setdefault(str(r["project_id"]),
                                 {"categories": {}, "angles": {}, "by_day": [], "sources": {}})
        entry["sources"][r["category"]] = r["n"]
    for r in day_rows:
        entry = radar.setdefault(str(r["project_id"]),
                                 {"categories": {}, "angles": {}, "by_day": [], "sources": {}})
        entry["by_day"].append({"day": str(r["day"]), "count": r["n"]})
    gates: dict[str, dict] = {}
    for r in gate_rows:
        gates.setdefault(str(r["project_id"]),
                         {"gate_name": r["gate_name"],
                          "target_date": str(r["target_date"]) if r["target_date"] else None,
                          "status": r["status"]})
    for entry in radar.values():
        entry["category_progress"] = category_progress(entry.get("sources") or {})
    projects_out = []
    for r in projects:
        entry = _out(r)
        entry["recommendation"] = recommendation_out(entry.get("recommendation"))
        projects_out.append(entry)
    return {
        "projects": projects_out,
        "signals": [_out(r) for r in signals],
        "radar": radar,
        "gates": gates,
        "source_targets": SOURCE_TARGETS,
        "counts": {
            "unread": sum(r["unread"] for r in projects),
            "total": sum(r["total"] for r in projects),
            "projects": len(projects),
        },
    }

@router.get("/projects/{project_id}/monitoring")
async def monitoring_dashboard(project=Depends(project_for_user), pool=Depends(get_pool)):
    pid = project["id"]
    settings = await ensure_settings(pool, pid)
    signals = await pool.fetch(
        """SELECT * FROM evidence_signals WHERE project_id=$1
           ORDER BY (status='unread') DESC, created_at DESC LIMIT 100""", pid)
    counts = await pool.fetchrow(
        """SELECT count(*) FILTER (WHERE status='unread') AS unread, count(*) AS total,
                  count(*) FILTER (WHERE created_at > now() - interval '7 days') AS last_7_days
           FROM evidence_signals WHERE project_id=$1""", pid)
    by_day = await pool.fetch(
        """SELECT date_trunc('day', created_at)::date AS day, count(*) AS n
           FROM evidence_signals WHERE project_id=$1 AND created_at > now() - interval '30 days'
           GROUP BY day ORDER BY day""", pid)
    categories = await pool.fetch(
        """SELECT category, count(*) AS n FROM sources WHERE project_id=$1 GROUP BY category""", pid)
    # Radar counts come from the whole table, not the 100-signal list above,
    # so the chart always matches the database.
    signal_categories = await pool.fetch(
        """SELECT category, count(*) AS n FROM evidence_signals
           WHERE project_id=$1 AND category IS NOT NULL GROUP BY category""", pid)
    signal_angles = await pool.fetch(
        """SELECT angle, count(*) AS n FROM evidence_signals
           WHERE project_id=$1 AND angle IS NOT NULL GROUP BY angle""", pid)
    gates = await pool.fetch(
        """SELECT gate_name, target_date, status FROM decision_gates
           WHERE project_id=$1 ORDER BY target_date NULLS LAST LIMIT 5""", pid)
    affected_ids = sorted({str(x) for s_ in signals for x in (s_["affected_item_ids"] or [])})
    findings = {}
    if affected_ids:
        rows = await pool.fetch(
            """SELECT id, claim_text, technology, operating_conditions, confidence, status
               FROM evidence_items WHERE project_id=$1 AND id = ANY($2::uuid[])""",
            pid, [UUID(x) for x in affected_ids])
        findings = {str(r["id"]): _out(r) for r in rows}
    return {
        "settings": _out(settings),
        "signals": [_out(s) for s in signals],
        "counts": dict(counts),
        "signals_by_day": [{"day": str(r["day"]), "count": r["n"]} for r in by_day],
        "source_categories": {r["category"]: r["n"] for r in categories},
        "signal_categories": {r["category"]: r["n"] for r in signal_categories},
        "signal_angles": {r["angle"]: r["n"] for r in signal_angles},
        "source_targets": SOURCE_TARGETS,
        "category_progress": category_progress(
            {r["category"]: r["n"] for r in categories}),
        "gates": [{"gate_name": r["gate_name"],
                   "target_date": str(r["target_date"]) if r["target_date"] else None,
                   "status": r["status"]} for r in gates],
        "affected_findings": findings,
    }


@router.put("/projects/{project_id}/monitoring/settings")
async def update_settings(body: SettingsIn, project=Depends(project_for_user),
                          user: UUID = Depends(require_user), pool=Depends(get_pool)):
    check_role(await role_in(pool, project["id"], user), "researcher")
    await ensure_settings(pool, project["id"])
    row = await pool.fetchrow(
        """UPDATE project_monitoring SET
               enabled = COALESCE($2, enabled),
               interval_hours = COALESCE($3, interval_hours),
               updated_at = now()
           WHERE project_id=$1 RETURNING *""",
        project["id"], body.enabled, body.interval_hours)
    return {"settings": _out(row)}


@router.post("/projects/{project_id}/monitoring/check")
async def check_now(project=Depends(project_for_user), user: UUID = Depends(require_user),
                    pool=Depends(get_pool)):
    check_role(await role_in(pool, project["id"], user), "researcher")
    try:
        llms = get_llms()
    except Exception:
        llms = None
    result = await check_project(pool, get_embedder(), project["id"], llms=llms)
    return result


@router.patch("/projects/{project_id}/monitoring/signals/{signal_id}")
async def signal_status(signal_id: UUID, body: SignalStatusIn,
                        project=Depends(project_for_user), user: UUID = Depends(require_user),
                        pool=Depends(get_pool)):
    check_role(await role_in(pool, project["id"], user), "researcher")
    row = await pool.fetchrow(
        """UPDATE evidence_signals SET status=$3 WHERE id=$1 AND project_id=$2 RETURNING *""",
        signal_id, project["id"], body.status)
    if row is None:
        raise HTTPException(404, "signal not found")
    return {"signal": _out(row)}


@router.get("/projects/{project_id}/decision")
async def latest_decision(project=Depends(project_for_user), pool=Depends(get_pool)):
    row = await pool.fetchrow(
        """SELECT * FROM decision_reports WHERE project_id=$1 ORDER BY created_at DESC LIMIT 1""",
        project["id"])
    report = _out(row) if row else None
    return {"report": report, "limitations_note": LIMITATIONS_NOTE,
            "recommendation": recommendation_out(report.get("recommendation") if report else None),
            "final_document": await _final_document_out(pool, project["id"], report),
            "limitations": list(LIMITATION_CHALLENGES)}


@router.post("/projects/{project_id}/decision/generate")
async def generate_decision(project=Depends(project_for_user), user: UUID = Depends(require_user),
                            pool=Depends(get_pool)):
    """Regenerate the draft decision report WITH the full research document
    (the same builder the pipeline uses). The old endpoint inserted a report
    with no final document, so the newest version opened empty."""
    check_role(await role_in(pool, project["id"], user), "researcher")
    pid = project["id"]
    from .pipeline_auto import generate_decision_draft
    incomplete = [dict(r) for r in await pool.fetch(
        """SELECT w.title, COALESCE(r.status, 'not started') AS status
           FROM work_packages w JOIN tasks t ON t.work_package_id = w.id
           LEFT JOIN evidence_runs r ON r.task_id = t.id
           WHERE w.project_id = $1 AND (r.status IS NULL OR r.status <> 'complete')
           ORDER BY w.code NULLS LAST""", pid)]
    report_id = await generate_decision_draft(pool, pid, incomplete, user_id=user)
    row = await pool.fetchrow("SELECT * FROM decision_reports WHERE id=$1", report_id)
    report = _out(row)
    return {"report": report, "limitations_note": LIMITATIONS_NOTE,
            "recommendation": recommendation_out(report.get("recommendation")),
            "final_document": await _final_document_out(pool, pid, report)}


@router.post("/projects/{project_id}/decision/{report_id}/approve")
async def approve_decision(report_id: UUID, project=Depends(project_for_user),
                           user: UUID = Depends(require_user), pool=Depends(get_pool)):
    check_role(await role_in(pool, project["id"], user), "researcher")
    row = await pool.fetchrow(
        """UPDATE decision_reports SET status='approved', approved_by=$3, approved_at=now(),
               updated_at=now()
           WHERE id=$1 AND project_id=$2 RETURNING *""", report_id, project["id"], user)
    if row is None:
        raise HTTPException(404, "decision report not found")
    report = _out(row)
    return {"report": report, "limitations_note": LIMITATIONS_NOTE,
            "recommendation": recommendation_out(report.get("recommendation")),
            "final_document": await _final_document_out(pool, project["id"], report)}


@router.get("/projects/{project_id}/panel-comparison")
async def panel_comparison(project=Depends(project_for_user), pool=Depends(get_pool)):
    """Panel-of-models comparison rows per work package, from the stored evidence runs
    (model_a/model_b/judge/disagreement) — topic/failure mechanism, each model's claim,
    evidence status and the action it needs."""
    rows = await _panel_rows(pool, project["id"])
    return {"rows": rows, "model_comparison": rows}


@router.get("/projects/{project_id}/knowledge-graph")
async def project_knowledge_graph(project=Depends(project_for_user), pool=Depends(get_pool)):
    """Linked entities from what the project holds: materials/technologies,
    studies/sources, manufacturers, findings and work packages."""
    pid = project["id"]
    sources = await pool.fetch(
        """SELECT id, title, abstract, venue, year, doi, source_url, category
           FROM sources WHERE project_id=$1 ORDER BY created_at""", pid)
    findings = await pool.fetch(
        """SELECT i.id, i.seq, i.claim_text, i.quote, i.status, i.confirmed, i.source_id,
                  i.technology, i.operating_conditions, i.limitations, w.title AS wp_title
           FROM evidence_items i JOIN tasks t ON t.id = i.task_id
           LEFT JOIN work_packages w ON w.id = t.work_package_id
           WHERE i.project_id=$1 ORDER BY i.seq""", pid)
    packages = await pool.fetch(
        "SELECT code, title FROM work_packages WHERE project_id=$1 ORDER BY code", pid)
    return knowledge_graph([dict(r) for r in sources], [dict(r) for r in findings],
                           [dict(r) for r in packages])


@router.get("/projects/{project_id}/boundaries")
async def project_boundaries(project=Depends(project_for_user), pool=Depends(get_pool)):
    """Operating-boundary evidence status (pressure, temperature, fluid composition,
    H2S/CO2, diameter, service life, standards, UAE infrastructure) from the findings."""
    findings = await pool.fetch(
        """SELECT seq, claim_text, quote, status, confirmed, technology,
                  operating_conditions, limitations
           FROM evidence_items WHERE project_id=$1 ORDER BY seq""", project["id"])
    return {"boundaries": boundary_status([dict(r) for r in findings]),
            "limitations": list(LIMITATION_CHALLENGES)}
