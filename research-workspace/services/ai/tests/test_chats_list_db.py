"""GET /projects/{pid}/chats lists run threads as well as project chats (database tests; CI and the
local test database run them — they need TEST_DATABASE_URL and cannot run without Postgres)."""
from uuid import UUID

from tests.fakes import db_exec, hdr
from tests.test_sources_api import mk_project


def list_chats(api, project):
    r = api.get(f"/projects/{project}/chats", headers=hdr())
    assert r.status_code == 200, r.text
    return r.json()["chats"]


def make_research_task(api, project, title="Pilot study"):
    r = api.post(f"/projects/{project}/tasks", headers=hdr(), json={"title": title})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def make_thread(api, task_id):
    r = api.post(f"/tasks/{task_id}/threads", headers=hdr(), json={})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def make_chat(api, project, title=None):
    r = api.post(f"/projects/{project}/chats", headers=hdr(), json={"title": title} if title else {})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def set_run(db_url, task_id, project, status, started="-1 hour", finished=None):
    """One evidence_runs row for the task (the table holds at most one row per task)."""
    finished_sql = "now()" if finished is None else f"now() + interval '{finished}'"
    db_exec(db_url, lambda c: c.execute(
        "INSERT INTO evidence_runs (task_id, project_id, status, started_at, finished_at)"
        f" VALUES ($1, $2, $3, now() + interval '{started}', {finished_sql})",
        UUID(task_id), UUID(project), status))


def add_message(db_url, thread_id, role, content="hello", created=None):
    created_sql = "now()" if created is None else f"now() + interval '{created}'"
    db_exec(db_url, lambda c: c.execute(
        "INSERT INTO messages (thread_id, role, content, created_at)"
        f" VALUES ($1, $2, $3, {created_sql})",
        UUID(thread_id), role, content))


def test_run_thread_with_a_run_and_no_messages_is_listed(api, db_url):
    p = mk_project(api, mode="open_discovery")
    t = make_research_task(api, p, "Pilot study")
    th = make_thread(api, t)
    set_run(db_url, t, p, "complete")
    chats = list_chats(api, p)
    assert [c["id"] for c in chats] == [th]
    row = chats[0]
    assert row["kind"] == "research" and row["task_id"] == t
    assert row["title"] == "Pilot study"      # run threads are created untitled; the work package names them
    assert row["turns"] == 0


def test_research_task_with_no_run_is_not_listed(api, db_url):
    p = mk_project(api, mode="open_discovery")
    t = make_research_task(api, p)
    make_thread(api, t)                        # a thread exists, but the work package never ran
    assert list_chats(api, p) == []


def test_failed_and_waiting_runs(api, db_url):
    p = mk_project(api, mode="open_discovery")
    failed = make_research_task(api, p, "Failed one")
    make_thread(api, failed)
    set_run(db_url, failed, p, "failed", finished="+1 minute")   # finished after the waiting one: sorts first
    waiting = make_research_task(api, p, "Waiting one")
    make_thread(api, waiting)
    set_run(db_url, waiting, p, "waiting")
    chats = list_chats(api, p)
    # A failed run is listed too: the thread is where its error and Retry live, not a dead end. A just-failed
    # run sorts near the top, by its finished_at.
    assert [c["task_id"] for c in chats] == [failed, waiting]
    assert chats[0]["kind"] == "research" and chats[0]["title"] == "Failed one"


def test_only_the_latest_thread_per_work_package_is_listed(api, db_url):
    p = mk_project(api, mode="open_discovery")
    t = make_research_task(api, p)
    old = make_thread(api, t)
    db_exec(db_url, lambda c: c.execute(
        "UPDATE threads SET created_at = now() - interval '2 days' WHERE id=$1", UUID(old)))
    new = make_thread(api, t)
    set_run(db_url, t, p, "complete")
    chats = list_chats(api, p)
    assert [c["id"] for c in chats] == [new]


def test_just_finished_run_sorts_above_an_older_chat(api, db_url):
    p = mk_project(api, mode="open_discovery")
    chat = make_chat(api, p, "Old chat")
    add_message(db_url, chat, "user", "old question", created="-2 days")
    add_message(db_url, chat, "assistant", "old answer", created="-2 days")
    t = make_research_task(api, p, "Fresh run")
    th = make_thread(api, t)
    db_exec(db_url, lambda c: c.execute(
        "UPDATE threads SET created_at = now() - interval '3 days' WHERE id=$1", UUID(th)))
    set_run(db_url, t, p, "complete", started="-1 hour", finished=None)
    chats = list_chats(api, p)
    assert [c["id"] for c in chats] == [th, chat]      # finished just now beats a 2-day-old chat


def test_ordering_uses_run_finish_time_not_thread_creation(api, db_url):
    p = mk_project(api, mode="open_discovery")
    t = make_research_task(api, p, "Old run")
    th = make_thread(api, t)
    set_run(db_url, t, p, "complete", started="-3 days", finished="-2 days")
    chat = make_chat(api, p, "Recent chat")
    add_message(db_url, chat, "user", "recent question", created="-1 hour")
    add_message(db_url, chat, "assistant", "recent answer", created="-1 hour")
    chats = list_chats(api, p)
    assert [c["id"] for c in chats] == [chat, th]


def test_chat_threads_are_unchanged(api, db_url):
    p = mk_project(api, mode="open_discovery")
    answered = make_chat(api, p, "Answered")
    add_message(db_url, answered, "user", "q")
    add_message(db_url, answered, "assistant", "a")
    unanswered = make_chat(api, p, "Unanswered")
    add_message(db_url, unanswered, "user", "q")      # no assistant message: still hidden
    other = make_chat(api, p, "Other")
    add_message(db_url, other, "user", "q", created="-1 hour")
    add_message(db_url, other, "assistant", "a", created="-1 hour")
    chats = list_chats(api, p)
    assert [c["id"] for c in chats] == [answered, other]
    assert all(c["kind"] == "chat" for c in chats)
    assert all(c["turns"] == 1 for c in chats)
