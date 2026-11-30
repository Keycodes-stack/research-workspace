"""Fix 3b (backend half): a finished evidence run syncs the stored work_packages.progress to 100.

The list_projects derivation already counts a finished run as 100, but the stored progress stayed 0,
so list_tasks and the Word export disagreed with the UI. The sync must NOT touch tasks.status: the
approval lock (PUT /tasks/{id}/sources, approve) keys off tasks.status = 'draft'.

DB-backed (needs TEST_DATABASE_URL; CI runs these). Cannot run in the clone without a database.
"""
import asyncio
from uuid import UUID

from app import evidence
from tests.fakes import hdr
from tests.helpers import make_pool


def on_db(url, fn):
    """Run `async fn(pool)` on its own pool, outside the app's event loop."""
    async def go():
        pool = await make_pool(url)
        try:
            return await fn(pool)
        finally:
            await pool.close()
    return asyncio.run(go())


def make_project(api, packages):
    body = {
        "name": "Heat recovery", "mode": "open_discovery", "meta": {},
        "charter": {"type": "Technical Feasibility", "objective": "Recover heat"},
        "work_packages": packages,
    }
    r = api.post("/projects/complete", headers=hdr(), json=body)
    assert r.status_code == 201, r.text
    return r.json()


def runs_by_task(api, pid):
    runs = api.get(f"/projects/{pid}/evidence", headers=hdr()).json()["runs"]
    return {r["task_id"]: r for r in runs}


def stored_progress(db_url, tid):
    return on_db(db_url, lambda pool: pool.fetchval(
        "SELECT w.progress FROM tasks t LEFT JOIN work_packages w ON w.id=t.work_package_id WHERE t.id=$1",
        UUID(tid)))


def task_status(db_url, tid):
    return on_db(db_url, lambda pool: pool.fetchval(
        "SELECT status::text FROM tasks WHERE id=$1", UUID(tid)))


def test_completed_run_syncs_stored_progress_to_100(api, db_url):
    p = make_project(api, [{"title": "Pilot study"}])
    (tid, _), = runs_by_task(api, p["id"]).items()
    assert stored_progress(db_url, tid) == 0
    on_db(db_url, lambda pool: evidence._finish(pool, UUID(tid), "complete"))
    assert stored_progress(db_url, tid) == 100
    # list_tasks now agrees with the Progress card instead of reporting the stale 0.
    tasks = api.get(f"/projects/{p['id']}/tasks", headers=hdr()).json()["tasks"]
    assert next(t for t in tasks if t["id"] == tid)["progress"] == 100


def test_failed_run_leaves_stored_progress_alone(api, db_url):
    p = make_project(api, [{"title": "Pilot study"}])
    (tid, _), = runs_by_task(api, p["id"]).items()
    on_db(db_url, lambda pool: evidence._finish(pool, UUID(tid), "failed", error="boom"))
    assert stored_progress(db_url, tid) == 0


def test_completed_run_leaves_task_status_draft(api, db_url):
    # The sources stay changeable and the package stays approvable after a finished run.
    p = make_project(api, [{"title": "Pilot study"}])
    (tid, _), = runs_by_task(api, p["id"]).items()
    on_db(db_url, lambda pool: evidence._finish(pool, UUID(tid), "complete"))
    assert task_status(db_url, tid) == "draft"
