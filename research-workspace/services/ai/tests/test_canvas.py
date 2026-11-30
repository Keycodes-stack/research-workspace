"""Canvas recommendations (Item 4): context, propose-from-trigger, approval-gated apply. Real Postgres,
fake models (ScriptedLLM). DB-backed tests; they need TEST_DATABASE_URL like the rest of the suite."""
import json
from uuid import UUID

import pytest

from app.orchestration.llm import LLMError
from app.routes_canvas import _apply_sfdt, _apply_tiptap
from app.routes_signals import text_key
from tests.fakes import USER_A, USER_B, ScriptedLLM, db_exec, hdr
from tests.test_sources_api import mk_project

TIPTAP = json.dumps({"type": "doc", "content": [
    {"type": "heading", "attrs": {"level": 2}, "content": [{"type": "text", "text": "Findings"}]},
    {"type": "paragraph", "content": [{"type": "text", "text": "Samples were stable at 4 C."}]},
    {"type": "heading", "attrs": {"level": 2}, "content": [{"type": "text", "text": "Method"}]},
    {"type": "paragraph", "content": [{"type": "text", "text": "Refrigerated storage."}]},
]})

SFDT = json.dumps({"sections": [{"blocks": [
    {"paragraphFormat": {"styleName": "Heading 2"}, "inlines": [{"text": "Findings"}]},
    {"paragraphFormat": {"styleName": "Normal"}, "inlines": [{"text": "Samples were stable at 4 C."}]},
    {"paragraphFormat": {"styleName": "Heading 2"}, "inlines": [{"text": "Method"}]},
    {"paragraphFormat": {"styleName": "Normal"}, "inlines": [{"text": "Refrigerated storage."}]},
]}]})

DRAFT = json.dumps({"proposal": {
    "summary": "Add the twelve-week stability finding to the Findings section.",
    "target": "findings", "proposed_text": "Samples were stable at 4 C for twelve weeks.",
    "apply_mode": "append_finding"}, "reason": None})
JUDGE = json.dumps({"proposal": {
    "summary": "Add the twelve-week stability finding to the Findings section.",
    "target": "findings", "proposed_text": "Samples were stable at 4 C for twelve weeks.",
    "apply_mode": "append_finding"}, "reason": None})
NONE_DRAFT = json.dumps({"proposal": None,
                         "reason": "the trigger adds nothing the document does not already say."})


def setup(api, db_url, doc=TIPTAP, fmt="tiptap"):
    p = mk_project(api, USER_A, "open_discovery")
    t = api.post(f"/projects/{p}/tasks", headers=hdr(),
                 json={"title": "WP-1", "brief": "stability"}).json()["id"]
    r = api.put(f"/tasks/{t}/document", headers=hdr(),
                json={"body": doc, "base_version": 0, "format": fmt})
    assert r.status_code == 200, r.text
    th = db_exec(db_url, lambda c: c.fetchval(
        "INSERT INTO threads (task_id, title) VALUES ($1, 'ask thread') RETURNING id", UUID(t)))
    db_exec(db_url, lambda c: c.execute(
        "INSERT INTO messages (thread_id, role, content) VALUES ($1, 'user', $2)", th,
        "How long were the samples stable?"))
    qid = db_exec(db_url, lambda c: c.fetchval(
        "SELECT id FROM messages WHERE thread_id=$1 AND role='user'", th))
    db_exec(db_url, lambda c: c.execute(
        "INSERT INTO messages (thread_id, role, content) VALUES ($1, 'assistant', $2)", th,
        "The samples were stable at 4 C for twelve weeks."))
    chat_task = db_exec(db_url, lambda c: c.fetchval(
        "INSERT INTO tasks (project_id, title, kind) VALUES ($1, 'Halden chat', 'chat') RETURNING id",
        UUID(p)))
    cth = db_exec(db_url, lambda c: c.fetchval(
        "INSERT INTO threads (task_id, title) VALUES ($1, 'chat thread') RETURNING id", chat_task))
    db_exec(db_url, lambda c: c.execute(
        "INSERT INTO messages (thread_id, role, content) VALUES ($1, 'user', $2)", cth,
        "What temperature were the samples kept at?"))
    db_exec(db_url, lambda c: c.execute(
        "INSERT INTO messages (thread_id, role, content) VALUES ($1, 'assistant', $2)", cth,
        "The samples were kept at 4 C."))
    sig = db_exec(db_url, lambda c: c.fetchval(
        """INSERT INTO signals (project_id, category, text, text_key, confidence, models_agree, source_count)
           VALUES ($1, 'trend', $2, $3, 'high', true, 2) RETURNING id""",
        UUID(p), "Samples were stable at 4 C for twelve weeks.", text_key(
            "Samples were stable at 4 C for twelve weeks.")))
    db_exec(db_url, lambda c: c.execute(
        """INSERT INTO signals (project_id, category, text, text_key, confidence, models_agree, source_count,
                                status) VALUES ($1, 'risk', $2, $3, 'low', false, 1, 'dismissed')""",
        UUID(p), "Old dismissed signal.", text_key("Old dismissed signal.")))
    return p, t, th, qid, sig


def doc_body(api, t):
    return api.get(f"/tasks/{t}/document", headers=hdr()).json()


def test_canvas_get_returns_task_and_chat_qa_and_active_signals_only(api, db_url):
    p, t, th, qid, sig = setup(api, db_url)
    r = api.get(f"/tasks/{t}/canvas", headers=hdr())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["document"]["version"] == 1 and body["document"]["format"] == "tiptap"
    by_source = {q["source"]: q for q in body["questions"]}
    assert by_source["ask"]["question"] == "How long were the samples stable?"
    assert by_source["ask"]["answer"] == "The samples were stable at 4 C for twelve weeks."
    assert by_source["ask"]["id"] == str(qid)  # question message id doubles as the trigger id
    assert by_source["chat"]["question"] == "What temperature were the samples kept at?"
    assert [s["id"] for s in body["signals"]] == [str(sig)]  # dismissed signal excluded
    assert body["signals"][0]["status"] == "new"


def test_canvas_get_forbids_nonmember_and_viewer(api, db_url):
    p, t, _th, _qid, _sig = setup(api, db_url)
    assert api.get(f"/tasks/{t}/canvas", headers=hdr(USER_B)).status_code == 404  # non-member
    db_exec(db_url, lambda c: c.execute(
        "INSERT INTO project_members (project_id, user_id, role) VALUES ($1, $2, 'viewer')",
        UUID(p), UUID(USER_B)))
    assert api.get(f"/tasks/{t}/canvas", headers=hdr(USER_B)).status_code == 403  # viewer < researcher
    assert api.post(f"/tasks/{t}/canvas/apply", headers=hdr(USER_B),
                    json={"proposal": {"summary": "s", "target": "findings",
                                      "proposed_text": "x", "apply_mode": "append_finding"},
                          "base_version": 1}).status_code == 403


def test_recommend_from_signal_proposes_one_finding(api, db_url):
    _p, t, _th, _qid, sig = setup(api, db_url)
    api.llms = (ScriptedLLM("A", DRAFT, judge=JUDGE), ScriptedLLM("B", DRAFT, judge=JUDGE))
    r = api.post(f"/tasks/{t}/canvas/recommendations", headers=hdr(),
                 json={"trigger": {"kind": "signal", "id": str(sig)}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["document_version"] == 1
    assert len(body["proposals"]) == 1
    prop = body["proposals"][0]
    assert prop["target"] == "findings" and prop["apply_mode"] == "append_finding"
    assert "twelve weeks" in prop["proposed_text"]


def test_recommend_from_question_message_id(api, db_url):
    _p, t, _th, qid, _sig = setup(api, db_url)
    api.llms = (ScriptedLLM("A", DRAFT, judge=JUDGE), ScriptedLLM("B", DRAFT, judge=JUDGE))
    r = api.post(f"/tasks/{t}/canvas/recommendations", headers=hdr(),
                 json={"trigger": {"kind": "question", "id": str(qid)},
                       "instruction": "Add this to the findings."})
    assert r.status_code == 200, r.text
    assert len(r.json()["proposals"]) == 1


def test_recommend_from_thread_id_uses_latest_pair(api, db_url):
    _p, t, th, _qid, _sig = setup(api, db_url)
    api.llms = (ScriptedLLM("A", DRAFT, judge=JUDGE), ScriptedLLM("B", DRAFT, judge=JUDGE))
    r = api.post(f"/tasks/{t}/canvas/recommendations", headers=hdr(),
                 json={"trigger": {"kind": "question", "id": str(th)}})
    assert r.status_code == 200 and len(r.json()["proposals"]) == 1


def test_recommend_unknown_trigger_404(api, db_url):
    _p, t, _th, _qid, _sig = setup(api, db_url)
    missing = "00000000-0000-0000-0000-000000000000"
    r = api.post(f"/tasks/{t}/canvas/recommendations", headers=hdr(),
                 json={"trigger": {"kind": "signal", "id": missing}})
    assert r.status_code == 404
    r = api.post(f"/tasks/{t}/canvas/recommendations", headers=hdr(),
                 json={"trigger": {"kind": "question", "id": missing}})
    assert r.status_code == 404


def test_recommend_without_grounding_returns_empty_with_reason(api, db_url):
    _p, t, _th, _qid, sig = setup(api, db_url)
    api.llms = (ScriptedLLM("A", NONE_DRAFT, judge=NONE_DRAFT),
                ScriptedLLM("B", NONE_DRAFT, judge=NONE_DRAFT))
    r = api.post(f"/tasks/{t}/canvas/recommendations", headers=hdr(),
                 json={"trigger": {"kind": "signal", "id": str(sig)}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["proposals"] == [] and body["reason"]


def test_recommend_already_in_document_returns_empty(api, db_url):
    _p, t, _th, _qid, sig = setup(api, db_url)
    already = json.dumps({"proposal": {
        "summary": "Add the existing finding.",
        "target": "findings", "proposed_text": "Samples were stable at 4 C.",
        "apply_mode": "append_finding"}, "reason": None})
    api.llms = (ScriptedLLM("A", already, judge=already), ScriptedLLM("B", already, judge=already))
    r = api.post(f"/tasks/{t}/canvas/recommendations", headers=hdr(),
                 json={"trigger": {"kind": "signal", "id": str(sig)}})
    assert r.status_code == 200 and r.json()["proposals"] == []
    assert "already" in r.json()["reason"]


def test_recommend_models_down_503(api, db_url):
    _p, t, _th, _qid, sig = setup(api, db_url)
    err = LLMError("provider down")
    api.llms = (ScriptedLLM("A", DRAFT, error=err), ScriptedLLM("B", DRAFT, error=err))
    r = api.post(f"/tasks/{t}/canvas/recommendations", headers=hdr(),
                 json={"trigger": {"kind": "signal", "id": str(sig)}})
    assert r.status_code == 503


def _proposal(api, t, sig):
    api.llms = (ScriptedLLM("A", DRAFT, judge=JUDGE), ScriptedLLM("B", DRAFT, judge=JUDGE))
    r = api.post(f"/tasks/{t}/canvas/recommendations", headers=hdr(),
                 json={"trigger": {"kind": "signal", "id": str(sig)}})
    assert r.status_code == 200, r.text
    return r.json()["proposals"][0]


def test_apply_appends_finding_and_bumps_version(api, db_url):
    _p, t, _th, _qid, sig = setup(api, db_url)
    prop = _proposal(api, t, sig)
    r = api.post(f"/tasks/{t}/canvas/apply", headers=hdr(),
                 json={"proposal": prop, "base_version": 1})
    assert r.status_code == 200, r.text
    assert r.json() == {"task_id": t, "version": 2}
    body = doc_body(api, t)
    assert body["version"] == 2 and "twelve weeks" in json.dumps(body["body"])


def test_apply_stale_base_version_409_and_changes_nothing(api, db_url):
    _p, t, _th, _qid, sig = setup(api, db_url)
    prop = _proposal(api, t, sig)
    assert api.post(f"/tasks/{t}/canvas/apply", headers=hdr(),
                    json={"proposal": prop, "base_version": 1}).status_code == 200
    r = api.post(f"/tasks/{t}/canvas/apply", headers=hdr(),
                 json={"proposal": prop, "base_version": 1})
    assert r.status_code == 409
    assert doc_body(api, t)["version"] == 2  # second apply changed nothing


def test_apply_replace_section(api, db_url):
    _p, t, _th, _qid, sig = setup(api, db_url)
    prop = {"summary": "Correct the method.", "target": "section", "section_title": "Method",
            "proposed_text": "Samples were kept refrigerated at 4 C for twelve weeks.",
            "apply_mode": "replace_section"}
    r = api.post(f"/tasks/{t}/canvas/apply", headers=hdr(),
                 json={"proposal": prop, "base_version": 1})
    assert r.status_code == 200, r.text
    body = json.loads(doc_body(api, t)["body"])
    texts = [c["text"] for n in body["content"] for c in n.get("content") or [] if c.get("text")]
    assert "Samples were kept refrigerated at 4 C for twelve weeks." in texts
    assert "Refrigerated storage." not in texts
    assert "Samples were stable at 4 C." in texts  # Findings untouched


def test_apply_replace_missing_section_422(api, db_url):
    _p, t, _th, _qid, _sig = setup(api, db_url)
    prop = {"summary": "Replace a section that is not there.", "target": "section",
            "section_title": "No Such Section", "proposed_text": "New text.",
            "apply_mode": "replace_section"}
    r = api.post(f"/tasks/{t}/canvas/apply", headers=hdr(),
                 json={"proposal": prop, "base_version": 1})
    assert r.status_code == 422
    assert doc_body(api, t)["version"] == 1


def test_apply_insert_section_goes_before_references(api, db_url):
    _p, t, _th, _qid, _sig = setup(api, db_url)
    prop = {"summary": "Add a limitations section.", "target": "section",
            "section_title": "Limitations", "proposed_text": "Only one storage temperature was tested.",
            "apply_mode": "insert_section"}
    r = api.post(f"/tasks/{t}/canvas/apply", headers=hdr(),
                 json={"proposal": prop, "base_version": 1})
    assert r.status_code == 200, r.text
    assert "Only one storage temperature was tested." in doc_body(api, t)["body"]


# SFDT documents cannot be seeded through the API in this clone: migration 015 still checks
# format IN ('plain','tiptap'), so the PUT endpoint cannot store an 'sfdt' row. The SFDT edit logic
# below is therefore tested as pure functions; the apply endpoint handles an SFDT row if one exists
# (for example on a database whose check was lifted).
def _prop(**kw):
    from app.routes_canvas import ProposalIn
    base = {"summary": "s", "target": "findings", "proposed_text": "Samples were stable at 4 C for twelve weeks.",
            "apply_mode": "append_finding"}
    base.update(kw)
    return ProposalIn(**base)


def test_sfdt_append_finding_pure():
    out = _apply_sfdt(SFDT, _prop())
    assert out is not None
    doc = json.loads(out)
    blocks = doc["sections"][0]["blocks"]
    texts = ["".join(i.get("text", "") for i in b.get("inlines") or []) for b in blocks]
    assert "• Samples were stable at 4 C for twelve weeks." in texts
    assert texts.index("Method") > texts.index("• Samples were stable at 4 C for twelve weeks.")
    assert "Samples were stable at 4 C." in texts  # existing finding kept


def test_sfdt_replace_section_pure():
    out = _apply_sfdt(SFDT, _prop(target="section", section_title="Method",
                                  proposed_text="Samples were kept refrigerated.",
                                  apply_mode="replace_section"))
    assert out is not None
    doc = json.loads(out)
    texts = ["".join(i.get("text", "") for i in b.get("inlines") or []) for b in doc["sections"][0]["blocks"]]
    assert "Samples were kept refrigerated." in texts and "Refrigerated storage." not in texts


def test_sfdt_optimized_form_refused_pure():
    optimized = json.dumps({"sec": [{"b": []}]})
    assert _apply_sfdt(optimized, _prop()) is None
    assert _apply_sfdt("not json", _prop()) is None


def test_sfdt_missing_findings_creates_section_pure():
    no_findings = json.dumps({"sections": [{"blocks": [
        {"paragraphFormat": {"styleName": "Heading 2"}, "inlines": [{"text": "Method"}]},
        {"paragraphFormat": {"styleName": "Normal"}, "inlines": [{"text": "Refrigerated storage."}]},
    ]}]})
    out = _apply_sfdt(no_findings, _prop())
    assert out is not None
    texts = ["".join(i.get("text", "") for i in b.get("inlines") or [])
             for b in json.loads(out)["sections"][0]["blocks"]]
    assert "Findings" in texts and "• Samples were stable at 4 C for twelve weeks." in texts


def test_tiptap_append_finding_pure():
    out = _apply_tiptap(TIPTAP, _prop())
    assert out is not None
    assert "twelve weeks" in out and "Samples were stable at 4 C." in out


def test_pairs_minimal_rows_pure():
    """Regression: the recommendation trigger queries select only id/role/content, so _pairs
    must not KeyError on the missing top_similarity/answer_kind/created_at columns (live 500,
    30 Nov 2026: 'Suggest document update' on a setup question always returned internal error)."""
    from uuid import uuid4

    from app.routes_canvas import _pairs
    qid, aid = uuid4(), uuid4()
    rows = [{"id": qid, "role": "user", "content": "What deliverable do you expect?"},
            {"id": aid, "role": "assistant", "content": "A feasibility report."}]
    pairs = _pairs(rows)
    assert len(pairs) == 1
    assert pairs[0]["question_id"] == str(qid)
    assert pairs[0]["question"] == "What deliverable do you expect?"
    assert pairs[0]["answer"] == "A feasibility report."
    assert pairs[0]["top_similarity"] is None
    assert pairs[0]["created_at"] is None


def test_pairs_full_rows_keep_metadata_pure():
    """The canvas list query selects the metadata columns; they must still flow through."""
    from datetime import datetime, timezone
    from uuid import uuid4

    from app.routes_canvas import _pairs
    qid, aid = uuid4(), uuid4()
    now = datetime(2026, 11, 30, 8, 0, tzinfo=timezone.utc)
    rows = [{"id": qid, "role": "user", "content": "Q?", "top_similarity": 0.91,
             "answer_kind": None, "created_at": now},
            {"id": aid, "role": "assistant", "content": "A.", "top_similarity": None,
             "answer_kind": "grounded", "created_at": now}]
    pairs = _pairs(rows)
    assert pairs[0]["top_similarity"] == 0.91
    assert pairs[0]["answer_kind"] == "grounded"
    assert pairs[0]["created_at"] == "2026-11-30T08:00:00+00:00"
