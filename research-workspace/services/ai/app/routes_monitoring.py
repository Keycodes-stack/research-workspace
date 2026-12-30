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
                  pm.enabled, pm.interval_hours, pm.last_checked_at, pm.next_check_at
           FROM projects p
           JOIN project_members m ON m.project_id = p.id AND m.user_id = $1
           LEFT JOIN evidence_signals s ON s.project_id = p.id
           LEFT JOIN project_monitoring pm ON pm.project_id = p.id
           GROUP BY p.id, p.name, p.slug, pm.enabled, pm.interval_hours,
                    pm.last_checked_at, pm.next_check_at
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
    return {
        "projects": [_out(r) for r in projects],
        "signals": [_out(r) for r in signals],
        "radar": radar,
        "gates": gates,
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
    return {"report": _out(row) if row else None, "limitations_note": LIMITATIONS_NOTE}


@router.post("/projects/{project_id}/decision/generate")
async def generate_decision(project=Depends(project_for_user), user: UUID = Depends(require_user),
                            pool=Depends(get_pool)):
    check_role(await role_in(pool, project["id"], user), "researcher")
    pid = project["id"]
    items = [dict(r) for r in await pool.fetch(
        """SELECT i.id, i.status, i.confirmed, i.claim_text, w.title AS wp_title
           FROM evidence_items i JOIN tasks t ON t.id=i.task_id
           LEFT JOIN work_packages w ON w.id=t.work_package_id WHERE i.project_id=$1""", pid)]
    unread = await pool.fetchval(
        "SELECT count(*) FROM evidence_signals WHERE project_id=$1 AND status='unread'", pid)
    recommendation, risks = decide(items, unread)
    verified = sum(1 for i in items if i["status"] == "verified")
    confirmed = sum(1 for i in items if i["confirmed"])
    label = {"go": "Go", "conditional_go": "Conditional Go", "no_go": "No-Go"}[recommendation]
    summary = (f"{label} (draft, feasibility stage): {len(items)} finding(s), {verified} verified, "
               f"{confirmed} confirmed by both models, {unread} unread monitoring signal(s). "
               + LIMITATIONS_NOTE)
    row = await pool.fetchrow(
        """INSERT INTO decision_reports (project_id, recommendation, summary, risks, evidence_ids)
           VALUES ($1, $2, $3, $4::jsonb, $5::uuid[]) RETURNING *""",
        pid, recommendation, summary, json.dumps(risks), [i["id"] for i in items])
    return {"report": _out(row), "limitations_note": LIMITATIONS_NOTE}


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
    return {"report": _out(row), "limitations_note": LIMITATIONS_NOTE}
