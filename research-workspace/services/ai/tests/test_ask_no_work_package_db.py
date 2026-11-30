"""Asking a question in chat creates no work package (database tests; CI and the local test database run them).

Chatting only chats: the answer still renders with its sources and claims, but no work package is made — not
from the Home ask box, not from a follow-up in the same chat, and not from a follow-up inside a run thread.
The old auto-save (app/chat_work_package.py, the CHAT_WORK_PACKAGES flag, the on-demand save route) is gone.
"""
from uuid import UUID

from tests.fakes import db_exec, hdr
from tests.test_tasks_api import ask, models, setup


def wp_count(db_url, project):
    return db_exec(db_url, lambda c: c.fetchval(
        "SELECT count(*) FROM work_packages WHERE project_id=$1", UUID(project)))


def test_ask_creates_no_work_package_but_still_answers(api, db_url):
    p, s1, s2, t, th = setup(api, mode="open_discovery")
    api.llms = models()
    body = ask(api, th).json()
    assert body["kind"] == "consensus" and body["claims"]
    assert body["chunks"]                                       # the answer still carries its sources
    assert "work_package" not in body
    assert wp_count(db_url, p) == 0
    # The stored answer has no work package either, so history re-renders without the "Saved as" line.
    stored = api.get(f"/threads/{th}/messages", headers=hdr()).json()["messages"]
    final = next(m["final"] for m in stored if m["role"] == "assistant")
    assert "work_package" not in final


def test_a_follow_up_in_the_same_chat_creates_nothing(api, db_url):
    p, s1, s2, t, th = setup(api, mode="open_discovery")
    api.llms = models()
    first = ask(api, th).json()
    second = ask(api, th).json()
    assert "work_package" not in first and "work_package" not in second
    assert second["kind"] == "consensus"
    assert wp_count(db_url, p) == 0


def test_a_follow_up_in_a_run_thread_creates_no_new_work_package(api, db_url):
    p, s1, s2, t, th = setup(api, mode="open_discovery")
    api.llms = models()
    # The run thread: a thread on a real work package's own task (the thread a research run belongs to).
    wp = api.post(f"/projects/{p}/work-packages", headers=hdr(), json={"title": "Pilot"}).json()
    run_th = api.post(f"/tasks/{wp['id']}/threads", headers=hdr(), json={}).json()["id"]
    body = ask(api, run_th).json()
    assert body["kind"] == "consensus"
    assert "work_package" not in body
    assert wp_count(db_url, p) == 1     # only the work package the user made themselves


def test_the_on_demand_save_route_is_gone(api, db_url):
    p, s1, s2, t, th = setup(api, mode="open_discovery")
    api.llms = models()
    ask(api, th)
    assert api.post(f"/projects/{p}/chats/{th}/work-package", headers=hdr()).status_code == 404
    assert wp_count(db_url, p) == 0
