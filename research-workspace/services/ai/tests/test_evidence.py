"""Evidence library: pure logic (question, labels, references). The database flow is covered by the DB tests."""
import json
from datetime import date
from types import SimpleNamespace
from uuid import uuid4

from app.evidence import (
    REFERENCES_HEADING, STAGE_AUTO_ADVANCE, _plain, build_question, configured_models, findings_block,
    model_label, read_source_ids, references_block, search_text, sync_sections, sync_sfdt_findings,
)
from app.word_export import validate_rich_document, validate_sfdt


PROJECT = {
    "name": "Corolla 2030", "business_objective": "Cut chassis mass by 10%", "business_case": "Fuel economy targets",
    "expected_outcome": "A feasibility report", "in_scope": json.dumps(["aluminium", "steel"]),
    "out_of_scope": ["engine"],
}
WP = {"title": "Chassis research", "brief": "Compare alloys", "stage": "Discovery", "due_date": date(2027, 3, 1)}


def test_stage_auto_advance_is_one_step_and_never_reaches_decided():
    # The whole rule lives in this one mapping (provisional — manager to confirm). "Business Case" and
    # "Decided" have no entry, so a completed run leaves them exactly where they are.
    assert STAGE_AUTO_ADVANCE == {"Discovery": "Validation", "Validation": "Business Case"}
    assert "Decided" not in STAGE_AUTO_ADVANCE
    assert "Business Case" not in STAGE_AUTO_ADVANCE


def test_question_uses_project_and_work_package_fields():
    q = build_question(PROJECT, WP)
    assert "Objective: Cut chassis mass by 10%" in q
    assert "In scope: aluminium; steel" in q
    assert "Out of scope: engine" in q
    assert "Work package: Chassis research" in q
    assert "Due: 2027-03-01" in q


def test_question_skips_empty_fields():
    q = build_question({"name": "P"}, {"title": "W"})
    assert q.splitlines() == ["Project: P", "Work package: W"]


def test_search_text_is_short_and_starts_with_the_objective():
    # Objective-first: generic WP titles otherwise dilute the topic (see search_text).
    text = search_text(PROJECT, WP)
    assert text.startswith("Cut chassis mass by 10%")
    assert text.endswith("Chassis research")
    assert len(text) <= 300
    assert "  " not in text


def test_model_label_names_provider_and_model():
    assert model_label("mistral", "mistral-small-latest") == "Mistral mistral-small-latest"
    assert model_label("groq", "") == "Groq"
    assert model_label("", "x") == "Model x"


def test_configured_models_has_both_slots():
    labels = configured_models()
    assert set(labels) == {"model_a", "model_b"}
    assert all(v["label"] for v in labels.values())


def test_references_block_is_valid_rich_text_and_numbered_per_source():
    items = [
        {"source_id": "s1", "source_title": "Alloy study", "pub_year": 2024, "doi": "10.1/a", "confirmed": True},
        {"source_id": "s1", "source_title": "Alloy study", "pub_year": 2024, "doi": "10.1/a", "confirmed": False},
        {"source_id": "s2", "source_title": "Steel report", "pub_year": None, "source_url": "https://x.org/r",
         "confirmed": False},
    ]
    block = references_block(items)
    assert _plain(block[0]) == REFERENCES_HEADING
    body = json.dumps({"type": "doc", "content": block})
    validate_rich_document(body)                       # would raise if the editor could not show it
    entries = [_plain(li["content"][0]) for li in block[1]["content"]]
    assert entries[0].startswith("[1] Alloy study (2024). 10.1/a. independently corroborated.")
    assert entries[1].startswith("[2] Steel report. https://x.org/r. single review.")
    assert len(entries) == 2                           # one entry per source, not per claim


def test_references_block_without_evidence_says_so():
    block = references_block([])
    assert _plain(block[0]) == REFERENCES_HEADING
    assert "No evidence" in _plain(block[1])
    validate_rich_document(json.dumps({"type": "doc", "content": block}))


def test_references_show_the_access_date_when_known():
    from datetime import date
    items = [{"source_id": "s1", "source_title": "Alloy study", "pub_year": 2024, "doi": "10.1/a",
              "accessed_on": date(2026, 11, 24), "confirmed": True}]
    entries = [_plain(li["content"][0]) for li in references_block(items)[1]["content"]]
    assert entries[0] == "[1] Alloy study (2024). 10.1/a. Accessed 2026-11-24. independently corroborated."


# ---- Findings freshness in SFDT documents (saved from the editor) ----------------------------------------------

SFDT_ITEMS = [
    {"claim_text": "Stable at 4 C", "source_id": "s1", "source_title": "Alloy study", "confirmed": True},
    {"claim_text": "Costs rise with pressure", "source_id": "s2", "source_title": "Steel report",
     "confirmed": False},
    {"claim_text": "Alloy study agrees on mass", "source_id": "s1", "source_title": "Alloy study",
     "confirmed": True},
]
SFDT_LINES = ["Stable at 4 C [1]", "Costs rise with pressure [2] (single review)",
              "Alloy study agrees on mass [1]"]


def _sfdt_block(style, text):
    return {"paragraphFormat": {"styleName": style}, "inlines": [{"text": text}]}


def _sfdt_doc(blocks, extra=None):
    doc = {"sections": [{"sectionFormat": {"pageWidth": 595.3}, "blocks": blocks, "headersFooters": {}}],
           "styles": [{"name": "Normal", "type": "Paragraph"}]}
    if extra:
        doc.update(extra)
    return json.dumps(doc)


def _sfdt_texts(body):
    data = json.loads(body)
    return ["".join(i.get("text", "") for i in b.get("inlines") or [])
            for section in data["sections"] for b in section["blocks"]]


def test_sfdt_findings_are_refreshed_in_place_and_user_text_is_kept():
    body = _sfdt_doc([
        _sfdt_block("Title", "Storage"),
        _sfdt_block("Heading 1", "Background"),
        _sfdt_block("Normal", "My background."),
        _sfdt_block("Heading 2", "Findings"),
        _sfdt_block("Normal", "• stale finding [1]"),
        _sfdt_block("Normal", "• another stale one [2]"),
        _sfdt_block("Heading 2", "Recommendations"),
        _sfdt_block("Normal", "My recommendation."),
    ], extra={"comments": [{"commentId": "c1"}]})
    out = sync_sfdt_findings(body, SFDT_ITEMS)
    assert out is not None
    validate_sfdt(out)                                   # the editor still accepts the refreshed document
    texts = _sfdt_texts(out)
    assert "stale finding [1]" not in texts and "another stale one [2]" not in texts
    assert texts.index("Findings") < texts.index("• Stable at 4 C [1]")
    assert [t for t in texts if t.startswith("• ")] == ["• " + line for line in SFDT_LINES]
    assert "My background." in texts and "My recommendation." in texts   # the user's text stays
    assert texts.count("Findings") == 1
    assert texts.index("Recommendations") > texts.index("• Alloy study agrees on mass [1]")
    kept = json.loads(out)
    assert kept["sections"][0]["sectionFormat"] == {"pageWidth": 595.3}  # page setup is kept
    assert kept["comments"] == [{"commentId": "c1"}]                     # comments are kept


def test_sfdt_findings_refresh_stops_at_the_next_heading_but_keeps_deeper_headings_inside():
    body = _sfdt_doc([
        _sfdt_block("Heading 2", "Findings"),
        _sfdt_block("Normal", "• stale finding"),
        _sfdt_block("Heading 3", "Detail"),              # deeper than Findings: part of the section, replaced
        _sfdt_block("Normal", "stale detail"),
        _sfdt_block("Heading 1", "Appendix"),            # higher than Findings: ends the section
        _sfdt_block("Normal", "Kept appendix."),
    ])
    texts = _sfdt_texts(sync_sfdt_findings(body, SFDT_ITEMS))
    assert "stale finding" not in texts and "stale detail" not in texts and "Detail" not in texts
    assert "Kept appendix." in texts
    assert texts.index("Appendix") > texts.index("• Alloy study agrees on mass [1]")


def test_sfdt_findings_with_no_items_say_so_and_drop_the_stale_list():
    body = _sfdt_doc([_sfdt_block("Heading 2", "Findings"), _sfdt_block("Normal", "• stale finding [1]")])
    texts = _sfdt_texts(sync_sfdt_findings(body, []))
    assert texts == ["Findings", "No findings yet."]


def test_sfdt_findings_match_the_tiptap_wording():
    # The tiptap path was not changed: the same items give the same lines there, and the SFDT refresh writes
    # those lines (with the "• " bullet prefix the editor's converter uses).
    tiptap_lines = [_plain(li["content"][0]) for li in findings_block(SFDT_ITEMS)[1]["content"]]
    assert tiptap_lines == SFDT_LINES
    body = _sfdt_doc([_sfdt_block("Heading 2", "Findings"), _sfdt_block("Normal", "old")])
    texts = _sfdt_texts(sync_sfdt_findings(body, SFDT_ITEMS))
    assert [t[2:] for t in texts if t.startswith("• ")] == tiptap_lines


def test_sfdt_documents_with_unexpected_shapes_are_left_untouched():
    bad_bodies = [
        "not json{", "", "null", "[1, 2]",                     # unparseable / not a document object
        json.dumps({"type": "doc", "content": []}),             # no sections at all
        json.dumps({"sections": []}),                           # empty sections
        json.dumps({"sections": "nope"}),                       # sections is not a list
        json.dumps({"sections": [{"blocks": "nope"}]}),         # a section whose blocks are not a list
        json.dumps({"sections": [{}]}),                         # a section with no blocks
        _sfdt_doc([_sfdt_block("Heading 1", "Background"),     # no Findings heading anywhere
                   _sfdt_block("Normal", "Only background.")]),
        _sfdt_doc([{"inlines": [{"text": "Findings"}]}]),      # "Findings" text with no heading style
    ]
    for bad in bad_bodies:
        assert sync_sfdt_findings(bad, SFDT_ITEMS) is None


def test_sfdt_findings_split_across_inlines_still_match():
    # The editor can split one heading's text across inlines (comment markers, formatting); the heading is
    # still found by its joined text.
    body = _sfdt_doc([
        {"paragraphFormat": {"styleName": "Heading 2"},
         "inlines": [{"text": "Find"}, {"text": "ings"}]},
        _sfdt_block("Normal", "• stale"),
    ])
    assert "• Stable at 4 C [1]" in _sfdt_texts(sync_sfdt_findings(body, SFDT_ITEMS))


# ---- _add_references against a fake pool (no database): the SFDT wiring ---------------------------------------

class _FakePool:
    """A work_package_documents row plus an evidence_runs flag, with the version check _add_references relies on."""

    def __init__(self, body, fmt, version=3):
        self.row = {"body": body, "format": fmt, "version": version}
        self.saved = None
        self.flag = None

    async def fetchrow(self, _sql, _task_id):
        return dict(self.row)

    async def execute(self, sql, *args):
        if "work_package_documents" in sql:
            if args[2] == self.row["version"]:
                self.saved = args[1]
                self.row["version"] += 1
                return "UPDATE 1"
            return "UPDATE 0"
        if "references_added=true" in sql:
            self.flag = True
        elif "references_added=false" in sql:
            self.flag = False
        return "UPDATE 1"


def _run_add_references(pool, items):
    import asyncio
    from uuid import uuid4

    from app.evidence import _add_references
    asyncio.run(_add_references(pool, uuid4(), items))


def test_add_references_refreshes_an_sfdt_document():
    body = _sfdt_doc([_sfdt_block("Heading 2", "Findings"), _sfdt_block("Normal", "• stale finding [1]")])
    pool = _FakePool(body, "sfdt")
    _run_add_references(pool, SFDT_ITEMS)
    assert pool.saved is not None and pool.flag is True
    assert "stale finding" not in _sfdt_texts(pool.saved)
    assert "• Stable at 4 C [1]" in _sfdt_texts(pool.saved)


def test_add_references_leaves_an_unusable_sfdt_document_untouched():
    pool = _FakePool(_sfdt_doc([_sfdt_block("Heading 1", "Background")]), "sfdt")
    _run_add_references(pool, SFDT_ITEMS)
    assert pool.saved is None and pool.flag is False


def test_add_references_tiptap_behavior_is_unchanged():
    doc = {"type": "doc", "content": [
        {"type": "heading", "attrs": {"level": 2}, "content": [{"type": "text", "text": "Findings"}]},
        {"type": "paragraph", "content": [{"type": "text", "text": "stale finding"}]},
    ]}
    pool = _FakePool(json.dumps(doc), "tiptap")
    _run_add_references(pool, SFDT_ITEMS)
    assert pool.saved is not None and pool.flag is True
    assert "stale finding" not in pool.saved
    assert "Stable at 4 C [1]" in pool.saved and "Evidence references" in pool.saved


# ---- document section sync (moved from the deleted chat-work-package tests: these test evidence.py, not chats) ----

def _text_of(node):
    return "".join(c.get("text", "") for c in node.get("content") or [] if isinstance(c, dict))


def _all_text(node) -> str:
    """Every piece of text under a node, including nested lists."""
    if node.get("type") == "text":
        return node.get("text", "")
    return " ".join(_all_text(c) for c in node.get("content") or [] if isinstance(c, dict))


_ONE_ITEM = [{"claim_text": "Stable at 4 C", "confirmed": True, "source_id": uuid4(),
              "source_title": "Smith 2024"}]


def test_sync_replaces_only_the_generated_sections_and_keeps_the_users_text():
    old = [
        {"type": "heading", "attrs": {"level": 1}, "content": [{"type": "text", "text": "Storage"}]},
        {"type": "paragraph", "content": [{"type": "text", "text": "My own introduction."}]},
        {"type": "heading", "attrs": {"level": 2}, "content": [{"type": "text", "text": "Findings"}]},
        {"type": "paragraph", "content": [{"type": "text", "text": "stale finding"}]},
        {"type": "heading", "attrs": {"level": 2}, "content": [{"type": "text", "text": "Recommendations"}]},
        {"type": "paragraph", "content": [{"type": "text", "text": "My recommendation."}]},
        {"type": "heading", "attrs": {"level": 2}, "content": [{"type": "text", "text": "Evidence references"}]},
        {"type": "paragraph", "content": [{"type": "text", "text": "[1] old"}]},
    ]
    out = sync_sections(old, findings_block(_ONE_ITEM), [])
    texts = [_text_of(n) for n in out]
    assert "My own introduction." in texts and "My recommendation." in texts       # the user's text stays
    assert "stale finding" not in texts and "[1] old" not in texts                  # generated text is replaced
    assert texts.index("Findings") < texts.index("Recommendations")                  # findings stay in their place
    assert texts.count("Findings") == 1
    assert "Stable at 4 C [1]" in _all_text({"content": out})


def test_sync_adds_findings_when_the_document_has_none():
    base = [{"type": "heading", "attrs": {"level": 1}, "content": [{"type": "text", "text": "Plain"}]}]
    out = sync_sections(base, findings_block([]), [])
    assert "Findings" in [_text_of(n) for n in out]


def test_read_sources_are_listed_once_in_reading_order():
    a, b = uuid4(), uuid4()
    hits = [SimpleNamespace(chunk_id=c) for c in ("c1", "c2", "c3")]
    meta = {"c1": {"source_id": a}, "c2": {"source_id": a}, "c3": {"source_id": b}}
    assert read_source_ids(hits, meta) == [a, b]
