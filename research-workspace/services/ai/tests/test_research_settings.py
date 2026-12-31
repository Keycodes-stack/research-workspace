"""Per-project research settings (workstream A).

Pure tests run without a database; the DB-backed tests need TEST_DATABASE_URL
and are skipped without it (see conftest)."""
import time

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.orchestration.llm import LLMError
from app.research_settings import (
    PANELS, ResearchSettings, build_panel_llms, defaults, normalize_research_settings,
    scholarly_search_enabled,
)
from tests.fakes import USER_A, USER_B, hdr
from tests.test_sources_api import mk_project
from tests.test_tasks_api import Q, ask, models, setup


# ---- pure: panel map + validation -------------------------------------------------

def test_panels_mirror_the_frontend_available_panels_only():
    # apps/web/lib/v2/design/ai/models.ts: only oss-gemini and gemini-qwen are available.
    assert set(PANELS) == {"oss-gemini", "gemini-qwen"}
    assert PANELS["oss-gemini"] == (("groq", "openai/gpt-oss-120b"), ("gemini", "gemini-3.5-flash-lite"))
    assert PANELS["gemini-qwen"] == (("gemini", "gemini-3.8-flash"), ("groq", "qwen/qwen3.8-27b"))


def test_settings_defaults_are_the_store_active_repos():
    # knowledge.ts: r1-r5 active, r6-r8 inactive.
    assert defaults() == {"evidence_scope": "both", "repo_ids": ["r1", "r2", "r3", "r4", "r5"],
                          "panel": "oss-gemini", "reasoning": "balanced",
                          "providers": ["openalex", "europepmc", "crossref", "semantic_scholar", "public_web"],
                          "categories": ["academic", "standards", "industry", "manufacturer",
                                         "commercial"]}
    assert ResearchSettings().model_dump() == defaults()


def test_unknown_panel_is_rejected():
    # The three unavailable frontend panels (sonar-opus, sonar-llama, sonar-mistral) and anything else: 422.
    for panel in ("sonar-opus", "sonar-llama", "sonar-mistral", "mistral-only", ""):
        with pytest.raises(ValidationError):
            ResearchSettings(panel=panel)


def test_unknown_scope_reasoning_and_repo_are_rejected():
    with pytest.raises(ValidationError):
        ResearchSettings(evidence_scope="papers")
    with pytest.raises(ValidationError):
        ResearchSettings(reasoning="thorough")
    with pytest.raises(ValidationError):
        ResearchSettings(repo_ids=["r1", "r9"])
    with pytest.raises(ValidationError):
        ResearchSettings(repo_ids=["r1", "Google Scholar"])


def test_repo_ids_are_de_duplicated_in_order():
    assert ResearchSettings(repo_ids=["r2", "r1", "r2"]).repo_ids == ["r2", "r1"]


def test_normalize_fills_defaults_and_ignores_unknown_keys():
    assert normalize_research_settings(None) == defaults()
    assert normalize_research_settings("{}") == defaults()
    assert normalize_research_settings("not json") == defaults()
    assert normalize_research_settings({"panel": "gemini-qwen"}) == {
        **defaults(), "panel": "gemini-qwen"}
    assert normalize_research_settings({"panel": "gemini-qwen", "future_key": 1}) == {
        **defaults(), "panel": "gemini-qwen"}
    # An invalid stored value falls back to all defaults rather than failing a read.
    assert normalize_research_settings({"panel": "sonar-opus"}) == defaults()
    assert normalize_research_settings({"repo_ids": ["r9"]}) == defaults()


def test_scholarly_gate_is_only_the_scholarly_repos():
    assert scholarly_search_enabled({"repo_ids": ["r1"]})
    assert scholarly_search_enabled({"repo_ids": ["r2", "r4", "r7"]})
    assert not scholarly_search_enabled({"repo_ids": ["r3", "r5", "r6", "r8"]})
    assert not scholarly_search_enabled({"repo_ids": []})


def test_panel_build_falls_back_to_the_global_pair(monkeypatch):
    sentinel = (object(), object())
    monkeypatch.setattr("app.research_settings.build_llms", lambda s: sentinel)
    # Unknown panel: straight to the global pair.
    assert build_panel_llms("no-such-panel", Settings(_env_file=None)) == (sentinel, None)
    # A panel whose key is missing (no GROQ_API_KEY / GEMINI_API_KEY here): also the global pair.
    assert build_panel_llms("oss-gemini", Settings(_env_file=None)) == (sentinel, None)


def test_panel_build_fails_when_the_global_pair_cannot_be_built_either():
    # No panel keys and no global keys: nothing to fall back to.
    with pytest.raises(LLMError):
        build_panel_llms("oss-gemini", Settings(_env_file=None))


# ---- DB-backed: write path + endpoint ----------------------------------------------

def _settings(api, pid, user=USER_A):
    r = api.get(f"/projects/{pid}", headers=hdr(user))
    assert r.status_code == 200, r.text
    return r.json()["research_settings"]


def test_create_with_settings_stores_them_outside_meta(api):
    body = {"name": "p", "mode": "open_discovery", "meta": {"lead": "Sara"},
            "research_settings": {"evidence_scope": "uploads", "panel": "gemini-qwen",
                                  "repo_ids": ["r1", "r2"], "reasoning": "deep",
                                  "providers": ["openalex", "crossref"],
                                  "categories": ["academic", "standards"]}}
    r = api.post("/projects", headers=hdr(), json=body)
    assert r.status_code == 201, r.text
    assert r.json()["research_settings"] == body["research_settings"]
    assert "research_settings" not in r.json()["meta"]
    assert _settings(api, r.json()["id"]) == body["research_settings"]


def test_create_without_settings_gets_defaults(api):
    pid = mk_project(api, USER_A, "open_discovery")
    assert _settings(api, pid) == defaults()


def test_create_complete_with_settings(api):
    body = {"name": "Heat recovery", "mode": "open_discovery", "meta": {},
            "charter": {"type": "Technical Feasibility", "objective": "Recover heat"},
            "work_packages": [{"title": "Pilot study"}],
            "research_settings": {"evidence_scope": "api", "panel": "gemini-qwen"}}
    r = api.post("/projects/complete", headers=hdr(), json=body)
    assert r.status_code == 201, r.text
    assert r.json()["research_settings"]["evidence_scope"] == "api"
    assert r.json()["research_settings"]["panel"] == "gemini-qwen"
    assert _settings(api, r.json()["id"])["evidence_scope"] == "api"


def test_settings_endpoint_updates_only_the_fields_sent(api):
    pid = mk_project(api, USER_A, "open_discovery")
    r = api.put(f"/projects/{pid}/research-settings", headers=hdr(),
                json={"panel": "gemini-qwen"})
    assert r.status_code == 200, r.text
    assert r.json()["research_settings"] == {**defaults(), "panel": "gemini-qwen"}


def test_settings_endpoint_rejects_unknown_values_with_422(api):
    pid = mk_project(api, USER_A, "open_discovery")
    for body in ({"panel": "sonar-opus"}, {"repo_ids": ["r9"]},
                 {"evidence_scope": "papers"}, {"reasoning": "thorough"}):
        assert api.put(f"/projects/{pid}/research-settings", headers=hdr(), json=body).status_code == 422
    assert _settings(api, pid) == defaults()          # nothing was stored


def test_settings_endpoint_auth(api):
    pid = mk_project(api, USER_A, "open_discovery")
    # A non-member gets 404 (the API never confirms the project exists).
    assert api.put(f"/projects/{pid}/research-settings", headers=hdr(USER_B),
                   json={"panel": "gemini-qwen"}).status_code == 404
    # A viewer member gets 403; add USER_B as a viewer first.
    api.post(f"/projects/{pid}/members", headers=hdr(),
             json={"user_id": USER_B, "role": "viewer"})
    assert api.put(f"/projects/{pid}/research-settings", headers=hdr(USER_B),
                   json={"panel": "gemini-qwen"}).status_code == 403


# ---- DB-backed: ask falls back to the stored scope ---------------------------------

def test_ask_without_scope_uses_the_stored_scope(api):
    api.llms = models()
    p, _s1, _s2, _t, th = setup(api, mode="open_discovery")
    api.put(f"/projects/{p}/research-settings", headers=hdr(), json={"evidence_scope": "uploads"})
    r = ask(api, th)                                   # no scope sent
    assert r.status_code == 200, r.text
    assert r.json()["kind"] == "consensus"            # answered from the upload, not from a search


def test_ask_without_scope_uses_stored_api_scope_and_never_reads_uploads(api):
    api.llms = models()
    p, _s1, _s2, _t, th = setup(api, mode="open_discovery")
    api.put(f"/projects/{p}/research-settings", headers=hdr(), json={"evidence_scope": "api"})
    r = ask(api, th)                                   # no scope sent, online=false
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["kind"] == "insufficient_evidence"     # no stored papers, no online search asked for
    assert "Liquid injection samples" not in body["content"]


def test_ask_with_an_explicit_scope_beats_the_stored_scope(api):
    api.llms = models()
    p, _s1, _s2, _t, th = setup(api, mode="open_discovery")
    api.put(f"/projects/{p}/research-settings", headers=hdr(), json={"evidence_scope": "api"})
    r = api.post(f"/threads/{th}/ask", headers=hdr(), json={"question": Q, "scope": "uploads"})
    assert r.status_code == 200, r.text
    assert r.json()["kind"] == "consensus"


# ---- DB-backed: run scope branching --------------------------------------------------

def _make_open_project_with_work_package(api):
    body = {"name": "Heat recovery", "mode": "open_discovery", "meta": {},
            "charter": {"type": "Technical Feasibility", "objective": "Recover heat"},
            "work_packages": [{"title": "Pilot study", "brief": "liquid injection stability"}]}
    r = api.post("/projects/complete", headers=hdr(), json=body)
    assert r.status_code == 201, r.text
    tasks = api.get(f"/projects/{r.json()['id']}/tasks", headers=hdr()).json()["tasks"]
    return r.json()["id"], tasks[0]["id"]


def _wait_for_run(api, tid, timeout_s=30):
    """Poll the run until it leaves queued/running (the research runs in the background)."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        run = api.get(f"/tasks/{tid}/evidence", headers=hdr()).json()["run"]
        if run and run["status"] not in ("queued", "running"):
            return run
        time.sleep(0.5)
    raise AssertionError(f"run for {tid} did not finish within {timeout_s}s")


@pytest.fixture
def _run_db(monkeypatch, db_url):
    """The research runs in a background task, where evidence.get_pool() is the real clients pool, not the
    FastAPI override the requests use — and evidence.get_s3() is the real MinIO client. Point the run at
    the test database (lazily, so the pool is created on the app's own event loop) and stub S3: the search
    is stubbed in these tests too, so no object store is ever touched."""
    from app import evidence
    from tests.fakes import FakeS3
    from tests.helpers import make_pool

    state = {}

    async def _pool():
        if "pool" not in state:
            state["pool"] = await make_pool(db_url)
        return state["pool"]

    monkeypatch.setattr(evidence, "get_pool", _pool)
    monkeypatch.setattr(evidence, "get_s3", lambda: FakeS3())


def test_run_with_api_scope_and_no_scholarly_repo_waits(api, monkeypatch, _run_db):
    from app import evidence

    pid, tid = _make_open_project_with_work_package(api)
    api.put(f"/projects/{pid}/research-settings", headers=hdr(),
            json={"evidence_scope": "api", "repo_ids": ["r5"]})   # drive only: no scholarly repo
    called = []

    async def _search(*args, **kwargs):
        called.append(True)
        raise AssertionError("search_and_store must not run when no scholarly repo is active")

    monkeypatch.setattr(evidence, "search_and_store", _search)
    assert api.post(f"/tasks/{tid}/evidence/run", headers=hdr()).status_code == 202
    run = _wait_for_run(api, tid)
    assert run["status"] == "waiting"
    assert "Online search is off for this project" in (run["statement"] or "")
    assert not called


def test_run_with_uploads_scope_never_searches_online(api, monkeypatch, _run_db):
    from app import evidence

    pid, tid = _make_open_project_with_work_package(api)
    api.put(f"/projects/{pid}/research-settings", headers=hdr(), json={"evidence_scope": "uploads"})
    called = []

    async def _search(*args, **kwargs):
        called.append(True)
        return [], [], None, {}

    monkeypatch.setattr(evidence, "search_and_store", _search)
    assert api.post(f"/tasks/{tid}/evidence/run", headers=hdr()).status_code == 202
    run = _wait_for_run(api, tid)
    assert run["status"] == "complete"
    assert run["statement"] == "No passage in the sources matches this work package yet."
    assert not called


def test_run_with_both_scope_and_no_scholarly_repo_searches_nothing_but_reads_uploads(api, monkeypatch, _run_db):
    from app import evidence

    pid, tid = _make_open_project_with_work_package(api)
    # "both" with no scholarly repo: the online search is skipped, uploads are still read (none here).
    api.put(f"/projects/{pid}/research-settings", headers=hdr(), json={"repo_ids": ["r5"]})
    called = []

    async def _search(*args, **kwargs):
        called.append(True)
        return [], [], None, {}

    monkeypatch.setattr(evidence, "search_and_store", _search)
    assert api.post(f"/tasks/{tid}/evidence/run", headers=hdr()).status_code == 202
    run = _wait_for_run(api, tid)
    assert run["status"] == "complete"
    assert run["statement"] == "No passage in the sources matches this work package yet."
    assert not called
