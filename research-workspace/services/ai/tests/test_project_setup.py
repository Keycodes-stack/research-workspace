"""Project setup: AI intake, AI assessment and the atomic create of a reviewed charter."""
import json

from app.orchestration.llm import LLMError
from app.routes_tasks import _clean_insights
from tests.fakes import ScriptedLLM, hdr


def pair(text=None, error=None):
    return ScriptedLLM("A", text or "", error=error), ScriptedLLM("B", text or "", error=error)


# ---- pure cleaning (no database needed) ------------------------------------

def test_insights_are_bounded_and_levels_are_normalised():
    raw = {
        "summary": "  Good plan  ", "recommendation": "Pilot first", "feasibility": 140,
        "stats": [{"label": "Feasibility", "value": "68%"}, {"label": "", "value": "x"}, "bad"],
        "risks": [
            {"risk": "Supplier delay", "likelihood": "very high", "impact": "HIGH", "mitigation": "dual source", "owner": "Ops"},
            {"risk": ""},
            "not a risk",
        ],
        "questions": ["Which sites?", "", 3],
        "nextSteps": ["Run the pilot"],
    }
    out = _clean_insights(raw, "model-x", "2026-11-22T00:00:00Z")
    assert out["summary"] == "Good plan"
    assert out["feasibility"] == 100
    assert out["stats"] == [{"label": "Feasibility", "value": "68%"}]
    assert [r["likelihood"] for r in out["risks"]] == ["Medium"]
    assert out["risks"][0]["impact"] == "High"
    assert len(out["risks"]) == 1
    assert out["questions"] == ["Which sites?", "3"]
    assert out["nextSteps"] == ["Run the pilot"]
    assert out["model"] == "model-x" and out["generatedAt"] == "2026-11-22T00:00:00Z"


def test_insights_from_garbage_still_have_the_full_shape():
    out = _clean_insights("not a dict", "m")
    assert out["feasibility"] == 50
    assert out["summary"] == "" and out["risks"] == [] and out["stats"] == []
    assert out["generatedAt"]  # filled in by the server


def test_clean_insights_drops_invented_risk_owners():
    raw = {"summary": "Viable", "feasibility": 70, "risks": [
        {"risk": "Supply", "likelihood": "High", "impact": "High", "mitigation": "Dual source",
         "owner": "Battery Tech Team"},
        {"risk": "Cost", "likelihood": "Medium", "impact": "Medium", "mitigation": "Track spend",
         "owner": "Sara Ahmed"},
        {"risk": "Delay", "likelihood": "Low", "impact": "Low", "mitigation": "Plan", "owner": "Project lead"},
    ]}
    out = _clean_insights(raw, "m", known_owners={"Sara Ahmed", "Research & Development"})
    assert [r["owner"] for r in out["risks"]] == ["", "Sara Ahmed", "Project lead"]
    # Without the allowlist nothing is dropped (existing behaviour).
    assert _clean_insights(raw, "m")["risks"][0]["owner"] == "Battery Tech Team"


def test_insights_facts_state_charter_dates_not_the_title_year():
    from app.routes_tasks import _insights_facts
    facts = _insights_facts({"name": "Solid-State Batteries for Electric Vehicles 2030",
                             "start": "2027-01-01", "target": "2027-06-30", "teams": []})
    assert "Target completion date (charter): 30 June 2027" in facts
    assert "Planned start date (charter): 01 January 2027" in facts
    assert "Teams assigned: none assigned yet" in facts
    assert "2030) is part of the title only" in facts


def test_non_finite_feasibility_falls_back_to_neutral():
    assert _clean_insights({"feasibility": float("nan")}, "m")["feasibility"] == 50
    assert _clean_insights({"feasibility": "high"}, "m")["feasibility"] == 50


def test_clean_intake_qa_keeps_only_answered_pairs():
    from app.routes_tasks import _clean_intake_qa

    assert _clean_intake_qa([
        {"question": "When would you like the project to start and finish?", "answer": "Jan – Jun 2027 (6 months)"},
        {"question": "What budget range are you planning for?", "answer": "  "},  # unanswered: dropped
        {"question": " ", "answer": "Something"},  # no question: dropped
        {"question": "What should this project cover?", "answer": "Technical feasibility only"},
        "not a pair",  # malformed: dropped
        {"question": "Extra", "answer": "Yes"},
    ]) == [
        {"question": "When would you like the project to start and finish?", "answer": "Jan – Jun 2027 (6 months)"},
        {"question": "What should this project cover?", "answer": "Technical feasibility only"},
        {"question": "Extra", "answer": "Yes"},
    ]
    assert _clean_intake_qa("not a list") == []
    assert _clean_intake_qa(None) == []
    # Long answers are cut, never rejected: a bad pair must not block creating the project.
    assert _clean_intake_qa([{"question": "Q", "answer": "x" * 5000}])[0]["answer"] == "x" * 2000
    # At most 12 pairs, in the order they were answered.
    assert len(_clean_intake_qa([{"question": f"Q{i}", "answer": "A"} for i in range(20)])) == 12


# ---- routes (need the Postgres fixture; CI runs them) -----------------------

def test_intake_asks_the_four_fixed_questions_first_then_the_ai_fills_the_charter(api):
    api.llms = pair(json.dumps({
        "patch": {"type": "Engineering & Validation", "objective": "Recover waste heat"},
        "reply": "Two quick questions.",
        "questions": [{"header": "Sites", "question": "Which sites?", "multi_select": False,
                       "options": [{"label": "Plant A"}, {"label": "Plant B"}]}],
        "done": False,
    }))
    # 1. the four fixed questions, with no AI drafting yet
    first = api.post("/projects/intake", headers=hdr(), json={"mode": "start", "text": "Recover heat", "draft": {}})
    assert first.status_code == 200
    body = first.json()
    assert body["patch"] == {} and body["done"] is False
    assert [q["header"] for q in body["questions"]] == ["Timeline", "Budget", "Scope", "Deliverable"]

    # 2. after the answers the AI fills the charter; a value it cannot fill is asked about, not guessed
    second = api.post("/projects/intake", headers=hdr(), json={
        "mode": "answer", "text": "Q: Timeline\nA: Jan 2027 - Jun 2027", "draft": body["patch"],
        "asked": [q["question"] for q in body["questions"]], "round": 1,
    })
    assert second.status_code == 200
    assert second.json()["patch"]["objective"] == "Recover waste heat"
    assert "Which sites?" in [q["question"] for q in second.json()["questions"]] and second.json()["done"] is False

    # 3. nothing left to ask: the charter is done
    api.llms = pair(json.dumps({"patch": {"lead": "Sara"}, "reply": "Done.", "questions": [], "done": True}))
    third = api.post("/projects/intake", headers=hdr(), json={
        "mode": "answer", "text": "Plant A", "draft": second.json()["patch"], "asked": ["Which sites?"], "round": 2,
    })
    assert third.status_code == 200
    assert third.json()["questions"] == [] and third.json()["done"] is True


def test_insights_endpoint_returns_the_cleaned_assessment(api):
    api.llms = pair(json.dumps({"summary": "Viable", "feasibility": 72, "risks": [], "questions": ["Cost?"]}))
    r = api.post("/projects/insights", headers=hdr(), json={"draft": {"name": "Heat", "objective": "Recover heat"}})
    assert r.status_code == 200
    assert r.json()["feasibility"] == 72 and r.json()["questions"] == ["Cost?"]


def test_insights_prompt_grounds_dates_and_teams(api):
    """P-046: the charter ends 30 June 2027 but the title says 2030 and no team is assigned. The model must be
    told the real dates and that no team exists, and an invented team must not survive as a risk owner."""
    api.llms = pair(json.dumps({
        "summary": "The final June 2030 reporting gate will be run by the Battery Tech Team.",
        "feasibility": 70,
        "risks": [{"risk": "Cell supply", "likelihood": "High", "impact": "High",
                   "mitigation": "Dual source", "owner": "Battery Tech Team"},
                  {"risk": "Cost overrun", "likelihood": "Medium", "impact": "Medium",
                   "mitigation": "Track spend", "owner": "Sara Ahmed"}],
        "questions": [], "nextSteps": [],
    }))
    draft = {"name": "Solid-State Batteries for Electric Vehicles 2030", "type": "Technical Feasibility",
             "objective": "Assess feasibility", "start": "2027-01-01", "target": "2027-06-30",
             "lead": "Sara Ahmed", "teams": [], "departments": ["Research & Development"]}
    r = api.post("/projects/insights", headers=hdr(), json={"draft": draft})
    assert r.status_code == 200
    _system, prompt = api.llms[0].calls[0]
    assert "Target completion date (charter): 30 June 2027" in prompt
    assert "Planned start date (charter): 01 January 2027" in prompt
    assert "Teams assigned: none assigned yet" in prompt
    assert "never that year" in prompt
    # The invented team is dropped as a risk owner; the genuinely assigned lead is kept.
    assert [risk["owner"] for risk in r.json()["risks"]] == ["", "Sara Ahmed"]


def test_insights_failure_is_a_503_not_a_crash(api):
    api.llms = pair(error=LLMError("provider down"))
    r = api.post("/projects/insights", headers=hdr(), json={"draft": {"name": "Heat"}})
    assert r.status_code == 503


def test_complete_stores_charter_assessment_and_packages_together(api):
    api.llms = pair()
    body = {
        "name": "Heat recovery", "mode": "open_discovery",
        "meta": {"lead": "Sara", "priority": "High"},
        "charter": {"type": "Technical Feasibility", "objective": "Recover heat", "departments": ["Engineering"], "mode": "open_discovery"},
        "work_packages": [{"title": "Pilot study", "brief": "{}"}],
        "insights": {"summary": "Viable", "feasibility": 70, "stats": [], "risks": [], "questions": [],
                     "nextSteps": [], "model": "A", "generatedAt": "2026-11-22T00:00:00Z"},
    }
    r = api.post("/projects/complete", headers=hdr(), json=body)
    assert r.status_code == 201
    created = r.json()
    assert [w["title"] for w in created["work_packages"]] == ["Pilot study"]

    listed = api.get("/projects", headers=hdr()).json()["projects"]
    project = next(p for p in listed if p["id"] == created["id"])
    assert project["meta"]["charter"]["objective"] == "Recover heat"
    assert project["meta"]["insights"]["feasibility"] == 70
    assert project["meta"]["lead"] == "Sara"

    tasks = api.get(f"/projects/{created['id']}/tasks", headers=hdr()).json()["tasks"]
    assert [t["title"] for t in tasks] == ["Pilot study"]


def test_complete_without_insights_stores_no_assessment(api):
    api.llms = pair()
    r = api.post("/projects/complete", headers=hdr(), json={"name": "Plain", "mode": "closed_repository", "meta": {}, "charter": {"type": "Technical Feasibility", "objective": "Plain"}})
    assert r.status_code == 201
    listed = api.get("/projects", headers=hdr()).json()["projects"]
    project = next(p for p in listed if p["id"] == r.json()["id"])
    assert "insights" not in project["meta"]


def test_complete_stores_intake_qa_as_setup_thread_shown_on_canvas(api):
    """The wizard's answered setup questions are stored with the project and come back on the canvas
    (source "chat", thread "Project setup"), newest first; an unanswered pair is never stored. The
    hidden chat task does not leak into the work package list."""
    api.llms = pair()
    body = {
        "name": "Heat recovery", "mode": "open_discovery",
        "meta": {"lead": "Sara", "priority": "High"},
        "charter": {"type": "Technical Feasibility", "objective": "Recover heat", "departments": ["Engineering"], "mode": "open_discovery"},
        "work_packages": [{"title": "Pilot study", "brief": "{}"}],
        "intake_qa": [
            {"question": "When would you like the project to start and finish?", "answer": "Jan – Jun 2027 (6 months)"},
            {"question": "What budget range are you planning for?", "answer": ""},  # unanswered: dropped
            {"question": "What should this project cover?", "answer": "Technical feasibility only"},
        ],
    }
    r = api.post("/projects/complete", headers=hdr(), json=body)
    assert r.status_code == 201, r.text
    created = r.json()
    task_id = created["work_packages"][0]["id"]

    tasks = api.get(f"/projects/{created['id']}/tasks", headers=hdr()).json()["tasks"]
    assert [t["title"] for t in tasks] == ["Pilot study"]  # the chat task stays hidden

    canvas = api.get(f"/tasks/{task_id}/canvas", headers=hdr())
    assert canvas.status_code == 200, canvas.text
    questions = canvas.json()["questions"]
    assert [(q["question"], q["answer"], q["source"], q["title"]) for q in questions] == [
        ("What should this project cover?", "Technical feasibility only", "chat", "Project setup"),
        ("When would you like the project to start and finish?", "Jan – Jun 2027 (6 months)", "chat", "Project setup"),
    ]


def test_complete_without_intake_qa_shows_no_questions_on_canvas(api):
    """A project created before this fix (or without the wizard) has no setup thread: the canvas
    keeps showing "No questions yet" for it, exactly as before."""
    api.llms = pair()
    r = api.post("/projects/complete", headers=hdr(), json={
        "name": "Plain", "mode": "open_discovery", "meta": {},
        "charter": {"type": "Technical Feasibility", "objective": "Plain"},
        "work_packages": [{"title": "Pilot study", "brief": "{}"}]})
    assert r.status_code == 201, r.text
    task_id = r.json()["work_packages"][0]["id"]
    canvas = api.get(f"/tasks/{task_id}/canvas", headers=hdr())
    assert canvas.status_code == 200, canvas.text
    assert canvas.json()["questions"] == []


# ---- research mode is detected, never asked -------------------------------

def test_research_mode_defaults_to_open_discovery():
    from app.routes_tasks import _detect_research_mode
    assert _detect_research_mode("Recover waste heat from plants", "", "{}") == "open_discovery"


def test_research_mode_is_closed_when_the_brief_says_approved_or_internal_only():
    from app.routes_tasks import _detect_research_mode
    assert _detect_research_mode("Use only approved sources for this study") == "closed_repository"
    assert _detect_research_mode("", "our confidential plant data") == "closed_repository"
    assert _detect_research_mode("Search the literature for hydrogen storage") == "open_discovery"


# ---- a slow main model hands over to the backup at once ----------------------

def test_project_setup_uses_backup_when_main_model_is_slow():
    import asyncio
    from app.routes_tasks import _complete_fast
    from app.orchestration.llm import FallbackLLM

    class Slow:
        name = "slow"
        async def complete(self, system, user):
            await asyncio.sleep(10)
            return "late"

    class Quick:
        name = "quick"
        async def complete(self, system, user):
            return '{"ok": true}'

    out = asyncio.run(_complete_fast(FallbackLLM(Slow(), Quick()), "sys", "user", seconds=0.05))
    assert out == '{"ok": true}'


def test_intake_uses_model_b_when_model_a_does_not_answer(api):
    from app.orchestration.llm import LLMError
    reply = json.dumps({"patch": {"objective": "Recover heat"}, "reply": "Drafted.", "questions": [], "done": True})
    api.llms = (ScriptedLLM("A", "", error=LLMError("A: no answer in 45s")), ScriptedLLM("B", reply))
    r = api.post("/projects/intake", headers=hdr(), json={"mode": "finish", "text": "Recover heat", "draft": {}})
    assert r.status_code == 200 and r.json()["patch"]["objective"] == "Recover heat"


def test_intake_merges_both_models_through_the_judge(api):
    """Item 3: A and B draft independently in parallel; the judge (Model A) merges them into one patch."""
    from app.routes_tasks import PROJECT_INTAKE_SYSTEM
    a_reply = json.dumps({"patch": {"objective": "Recover waste heat"}, "reply": "A draft.",
                          "questions": [], "done": True})
    b_reply = json.dumps({"patch": {"objective": "Recover waste heat", "type": "Engineering & Validation"},
                          "reply": "B draft.", "questions": [], "done": True})
    merged = json.dumps({"patch": {"objective": "Recover waste heat", "type": "Engineering & Validation"},
                         "reply": "Merged draft.", "questions": [], "done": True})
    api.llms = (ScriptedLLM("A", a_reply, judge=merged), ScriptedLLM("B", b_reply))
    r = api.post("/projects/intake", headers=hdr(), json={"mode": "answer", "text": "Plant A", "draft": {}, "round": 1})
    assert r.status_code == 200
    body = r.json()
    assert body["patch"] == {"objective": "Recover waste heat", "type": "Engineering & Validation"}
    assert body["reply"] == "Merged draft."
    assert body["questions"] == [] and body["done"] is True
    # Both models drafted from the intake prompt; Model A then judged (B was not asked to judge).
    assert api.llms[0].calls[0][0] == PROJECT_INTAKE_SYSTEM
    assert api.llms[1].calls[0][0] == PROJECT_INTAKE_SYSTEM
    assert len(api.llms[0].calls) == 2 and len(api.llms[1].calls) == 1
    assert any("cross-checker" in system for system, _ in api.llms[0].calls)


def test_intake_falls_back_to_model_a_when_the_judge_returns_nothing(api):
    """The judge is a merge step, not a gate: with no scripted verdict both judge calls return nothing, so the
    endpoint still returns Model A's valid draft instead of failing."""
    reply = json.dumps({"patch": {"objective": "Recover heat"}, "reply": "Drafted.",
                        "questions": [], "done": True})
    api.llms = pair(reply)
    r = api.post("/projects/intake", headers=hdr(), json={"mode": "finish", "text": "Recover heat", "draft": {}})
    assert r.status_code == 200
    assert r.json()["patch"]["objective"] == "Recover heat"
    assert r.json()["done"] is True


def test_intake_says_what_happened_when_both_models_fail(api, monkeypatch):
    from app.config import get_settings
    from app.orchestration.llm import LLMError
    monkeypatch.setattr(get_settings(), "intake_rounds", 1)     # one round keeps the test quick
    api.llms = (ScriptedLLM("A", "", error=LLMError("A: no answer in 45s")),
                ScriptedLLM("B", "", error=LLMError("B: HTTP 429")))
    r = api.post("/projects/intake", headers=hdr(), json={"mode": "finish", "text": "Recover heat", "draft": {}})
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "setup_assistant_unavailable"
    assert "did not answer in time" in r.json()["error"]["message"]
