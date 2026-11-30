"""Suggest work packages endpoint against real Postgres (needs TEST_DATABASE_URL; CI runs these).

Read-only like the refine bar: the suggestions are proposed, never written, so the
tests check the response shape, the access rules, the duplicate filter and the
soft-fail — not any new work package rows.
"""
import json
from uuid import UUID

from app.orchestration.llm import LLMError
from tests.fakes import USER_A, USER_B, ScriptedLLM, db_exec, hdr


def make_project(api, packages):
    body = {
        "name": "Heat recovery", "mode": "open_discovery", "meta": {},
        "charter": {"type": "Technical Feasibility", "objective": "Recover heat",
                    "in_scope": "Heat exchangers and storage", "out_scope": "Power generation"},
        "work_packages": packages,
    }
    r = api.post("/projects/complete", headers=hdr(), json=body)
    assert r.status_code == 201, r.text
    return r.json()


def suggest(api, pid, user=USER_A):
    return api.post(f"/projects/{pid}/suggest-work-packages", headers=hdr(user))


def test_researcher_gets_suggestions_and_duplicates_are_filtered(api):
    p = make_project(api, [{"title": "Pilot study"}])
    answer = json.dumps({"suggestions": [
        {"title": "Pilot study", "brief": "Already exists, must be dropped."},
        {"title": "pilot STUDY", "brief": "Same title, different case — also dropped."},
        {"title": "Costing", "brief": "What the heat recovery system costs to build and run."},
        {"title": "Materials", "brief": "Which materials survive the recovered heat."},
    ], "reply": "These cover costing and materials."})
    api.llms = (ScriptedLLM("A", answer), ScriptedLLM("B", answer))

    r = suggest(api, p["id"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert [s["title"] for s in body["suggestions"]] == ["Costing", "Materials"]
    assert body["suggestions"][0]["brief"].startswith("What the heat recovery system costs")
    assert body["reply"] == "These cover costing and materials."
    assert body["model"] == "A"
    # Nothing was written: the project still has only its one work package.
    listed = api.get("/projects", headers=hdr()).json()["projects"]
    assert next(x for x in listed if x["id"] == p["id"])["work_packages"] == 1


def test_non_member_gets_404_and_viewer_gets_403(api, db_url):
    p = make_project(api, [{"title": "Pilot study"}])
    assert suggest(api, p["id"], USER_B).status_code == 404  # non-member
    db_exec(db_url, lambda c: c.execute(
        "INSERT INTO project_members (project_id, user_id, role) VALUES ($1, $2, 'viewer')",
        UUID(p["id"]), UUID(USER_B)))
    assert suggest(api, p["id"], USER_B).status_code == 403  # viewer < researcher


def test_empty_model_reply_soft_fails_with_empty_suggestions(api):
    p = make_project(api, [])
    api.llms = (ScriptedLLM("A", "not json at all"), ScriptedLLM("B", "not json at all"))

    r = suggest(api, p["id"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["suggestions"] == []
    assert body["reply"]  # a plain sentence, not an error payload
    assert body["model"] == "A"


def test_model_error_soft_fails_with_empty_suggestions(api):
    p = make_project(api, [])
    api.llms = (ScriptedLLM("A", "", error=LLMError("provider down")),
                ScriptedLLM("B", "", error=LLMError("provider down")))

    r = suggest(api, p["id"])
    assert r.status_code == 200, r.text
    assert r.json()["suggestions"] == []
