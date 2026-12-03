"""Canvas-approved findings with evidence hyperlinks (evidence_filing + SFDT apply wiring).

Pure tests: no Postgres. The filing helper's DB logic runs against a small in-memory fake that
implements the asyncpg pool/connection surface file_claim uses (acquire/transaction/fetchrow/
fetchval/execute); the live-DB behaviour of file_claim (real chunk resolution, real seq, real
dedupe against the 12 P-059 items) is DB-only and left unexecuted here — it needs TEST_DATABASE_URL
and the live P-059 rows, so the backfill worker must prove it on the live DB before relying on it.
"""
import asyncio
import json
from uuid import UUID, uuid4

from app.evidence_filing import (
    build_sfdt_finding_paragraph,
    clean_claim_text,
    extract_cite_id,
    file_claim,
)
from app.routes_canvas import ProposalIn, _apply_sfdt
from app.word_export import sfdt_paragraphs

ITEM_ID = UUID("11111111-2222-3333-4444-555555555555")
CHUNK_ID = UUID("c87c0785-a693-4d5d-ab05-dbe351650626")
CLAIM = ("The automated Classic \"blink\" approach for asteroid detection yields the best "
         "astronomical seeing quality.")
PROPOSAL_TEXT = f"\u2022 {CLAIM} [cite: {CHUNK_ID}] (single-model)"

SFDT = json.dumps({"sections": [{"blocks": [
    {"paragraphFormat": {"styleName": "Heading 2"}, "inlines": [{"text": "Findings"}]},
    {"paragraphFormat": {"styleName": "Normal"}, "inlines": [{"text": "Samples were stable at 4 C."}]},
    {"paragraphFormat": {"styleName": "Heading 2"}, "inlines": [{"text": "Method"}]},
    {"paragraphFormat": {"styleName": "Normal"}, "inlines": [{"text": "Refrigerated storage."}]},
]}]})


def _prop(**kw):
    base = {"summary": "s", "target": "findings", "proposed_text": PROPOSAL_TEXT,
            "apply_mode": "append_finding"}
    base.update(kw)
    return ProposalIn(**base)


def _block_texts(doc):
    return ["".join(i.get("text", "") for i in b.get("inlines") or [])
            for b in doc["sections"][0]["blocks"]]


# ---- pure field building ----------------------------------------------------------------------------

def test_build_sfdt_finding_paragraph_exact_editor_shape():
    """The inline sequence replicates the editor's ALEM bullet (P-059 backup, block 13) exactly:
    bullet prefix / begin (fieldType 0, hasFieldEnd) / field-code inline / separator (fieldType 2) /
    display inline (Single underline, #0563c1) / end (fieldType 1). Only the trailing " [n]"
    source-number inline is left out — its number is assigned by _findings_lines order at run time
    and cannot be derived for a single appended finding."""
    block = build_sfdt_finding_paragraph(CLAIM, ITEM_ID)
    assert block["paragraphFormat"] == {
        "borders": {"top": {}, "left": {}, "right": {}, "bottom": {},
                    "horizontal": {}, "vertical": {}},
        "styleName": "Normal", "listFormat": {}}
    assert block["characterFormat"] == {}
    field_cf = {"underline": "None", "fontColor": "#00000000"}
    assert block["inlines"] == [
        {"characterFormat": {}, "text": "\u2022 "},
        {"characterFormat": field_cf, "fieldType": 0, "hasFieldEnd": True},
        {"characterFormat": field_cf,
         "text": f' HYPERLINK \\l "evidence-{ITEM_ID}" \\o "View evidence" '},
        {"characterFormat": field_cf, "fieldType": 2},
        {"characterFormat": {"underline": "Single", "fontColor": "#0563c1"}, "text": CLAIM},
        {"characterFormat": field_cf, "fieldType": 1},
    ]


def test_build_strips_cite_marker_and_bullet_from_display():
    block = build_sfdt_finding_paragraph(PROPOSAL_TEXT, ITEM_ID)
    display = [i["text"] for i in block["inlines"]
               if i.get("characterFormat", {}).get("underline") == "Single"]
    assert display == [f"{CLAIM} (single-model)"]
    joined = "".join(i.get("text", "") for i in block["inlines"])
    assert "[cite:" not in joined
    assert "\u2022 \u2022" not in joined


def test_extract_cite_id_first_marker_only():
    assert extract_cite_id(PROPOSAL_TEXT) == CHUNK_ID
    other = uuid4()
    assert extract_cite_id(f"a [cite: {CHUNK_ID}] b [cite: {other}]") == CHUNK_ID
    assert extract_cite_id("no marker here") is None
    assert extract_cite_id("short [cite: c87c0785] only") is None


def test_clean_claim_text_keeps_prose_verbatim():
    assert clean_claim_text(PROPOSAL_TEXT) == f"{CLAIM} (single-model)"
    assert clean_claim_text("-5% growth in a year") == "-5% growth in a year"
    assert clean_claim_text("  spaced\n\n out   claim  ") == "spaced out claim"
    assert clean_claim_text("[cite: c87c0785-a693-4d5d-ab05-dbe351650626]") == ""


# ---- SFDT apply wiring ------------------------------------------------------------------------------

def test_apply_sfdt_append_finding_linked():
    out = _apply_sfdt(SFDT, _prop(), ITEM_ID)
    assert out is not None
    doc = json.loads(out)
    texts = _block_texts(doc)
    linked = next(b for b in doc["sections"][0]["blocks"]
                  if any(i.get("fieldType") == 0 for i in b.get("inlines") or []))
    assert linked == build_sfdt_finding_paragraph(PROPOSAL_TEXT, ITEM_ID)
    assert "HYPERLINK" in "".join(texts)
    # The field code is editor machinery, not document text: the export reads the display text only.
    exported = sfdt_paragraphs(out)
    assert any(CLAIM in line for line in exported)
    assert not any("HYPERLINK" in line for line in exported)
    assert not any("[cite:" in line for line in exported)
    assert texts.index("Method") > texts.index(next(t for t in texts if CLAIM in t))


def test_apply_sfdt_append_finding_plain_without_item_id():
    """No citation filed (or no citation at all): the append is plain text exactly as before,
    including the [cite:] marker verbatim."""
    out = _apply_sfdt(SFDT, _prop())
    assert out is not None
    texts = _block_texts(json.loads(out))
    assert f"\u2022 {PROPOSAL_TEXT}" in texts
    assert not any("fieldType" in i for b in json.loads(out)["sections"][0]["blocks"]
                   for i in b.get("inlines") or [])


def test_apply_sfdt_item_id_ignored_for_sections():
    out = _apply_sfdt(SFDT, _prop(target="section", section_title="Method",
                                  proposed_text="Samples were kept refrigerated.",
                                  apply_mode="replace_section"), ITEM_ID)
    assert out is not None
    doc = json.loads(out)
    assert not any("fieldType" in i for b in doc["sections"][0]["blocks"]
                   for i in b.get("inlines") or [])
    assert "Samples were kept refrigerated." in _block_texts(doc)


def test_apply_sfdt_linked_creates_findings_section_when_missing():
    no_findings = json.dumps({"sections": [{"blocks": [
        {"paragraphFormat": {"styleName": "Heading 2"}, "inlines": [{"text": "Method"}]},
        {"paragraphFormat": {"styleName": "Normal"}, "inlines": [{"text": "Refrigerated storage."}]},
    ]}]})
    out = _apply_sfdt(no_findings, _prop(), ITEM_ID)
    assert out is not None
    blocks = json.loads(out)["sections"][0]["blocks"]
    assert any(i.get("fieldType") == 0 for b in blocks for i in b.get("inlines") or [])
    assert "Findings" in _block_texts(json.loads(out))


# ---- filing helper against a fake DB ------------------------------------------------------------------

class _Tx:
    async def __aenter__(self):
        return None

    async def __aexit__(self, *exc):
        return False


class _Acquire:
    def __init__(self, conn):
        self.conn = conn

    async def __aenter__(self):
        return self.conn

    async def __aexit__(self, *exc):
        return False


class FakeConn:
    """In-memory stand-in for an asyncpg connection, matching on the SQL file_claim issues."""

    def __init__(self, db):
        self.db = db

    def transaction(self):
        return _Tx()

    async def fetchrow(self, sql, *args):
        if "FROM tasks WHERE id" in sql:
            pid = self.db["tasks"].get(args[0])
            return {"project_id": pid} if pid else None
        if "FROM evidence_runs WHERE task_id" in sql:
            rid = self.db["runs"].get(args[0])
            return {"id": rid} if rid else None
        if "FROM chunks c JOIN sources" in sql:
            return self.db["chunks"].get(args[0])
        if "FROM evidence_items" in sql and "ANY(chunk_ids)" in sql:
            task_id, chunk_id, text = args
            for item in self.db["items"]:
                if item["task_id"] == task_id and (
                        chunk_id in item["chunk_ids"] or item["claim_text"] == text):
                    return {"id": item["id"]}
            return None
        raise AssertionError(f"unexpected fetchrow: {sql[:80]}")

    async def fetchval(self, sql, *args):
        if "MAX(seq)" in sql:
            seqs = [i["seq"] for i in self.db["items"] if i["project_id"] == args[0]]
            return max(seqs) if seqs else 0
        if "INSERT INTO evidence_items" in sql:
            (run_id, task_id, project_id, seq, claim_text, chunk_ids, source_id,
             source_title, doi, source_url, origin, pub_year, accessed_on) = args
            item = {"id": uuid4(), "run_id": run_id, "task_id": task_id, "project_id": project_id,
                    "seq": seq, "claim_text": claim_text, "quote": "", "status": "pending",
                    "found_by": [], "confirmed": False, "chunk_ids": list(chunk_ids),
                    "source_id": source_id, "source_title": source_title, "doi": doi,
                    "source_url": source_url, "origin": origin, "pub_year": pub_year,
                    "accessed_on": accessed_on}
            self.db["items"].append(item)
            return item["id"]
        raise AssertionError(f"unexpected fetchval: {sql[:80]}")

    async def execute(self, sql, *args):
        return "SELECT 0"


class FakePool:
    def __init__(self, db):
        self.db = db

    def acquire(self):
        return _Acquire(FakeConn(self.db))


def _fake_db(with_run=True, with_chunk=True):
    task_id, project_id, run_id = uuid4(), uuid4(), uuid4()
    db = {"tasks": {task_id: project_id}, "runs": {}, "chunks": {}, "items": []}
    if with_run:
        db["runs"][task_id] = run_id
    if with_chunk:
        db["chunks"][CHUNK_ID] = {
            "chunk_id": CHUNK_ID, "source_id": uuid4(), "title": "Blink paper",
            "doi": "10.1109/aqtr.2018.8402768", "source_url": None,
            "origin": "openalex", "year": 2018}
    return db, task_id, project_id


def _run(coro):
    return asyncio.run(coro)


def test_file_claim_inserts_one_pending_item_with_source_fields():
    db, task_id, project_id = _fake_db()
    item_id = _run(file_claim(FakePool(db), task_id, PROPOSAL_TEXT, CHUNK_ID))
    assert item_id is not None
    assert len(db["items"]) == 1
    item = db["items"][0]
    assert item["id"] == item_id
    assert item["claim_text"] == f"{CLAIM} (single-model)"
    assert item["status"] == "pending" and item["confirmed"] is False
    assert item["found_by"] == [] and item["quote"] == ""
    assert item["chunk_ids"] == [CHUNK_ID]
    assert item["source_id"] == db["chunks"][CHUNK_ID]["source_id"]
    assert item["doi"] == "10.1109/aqtr.2018.8402768"
    assert item["source_url"] == "https://doi.org/10.1109/aqtr.2018.8402768"
    assert item["pub_year"] == 2018 and item["seq"] == 1
    assert item["task_id"] == task_id and item["project_id"] == project_id


def test_file_claim_dedupes_by_chunk_and_by_claim():
    db, task_id, _ = _fake_db()
    first = _run(file_claim(FakePool(db), task_id, PROPOSAL_TEXT, CHUNK_ID))
    # Same chunk, reworded claim: still the same item, no second row.
    again = _run(file_claim(FakePool(db), task_id, "A different wording.", CHUNK_ID))
    assert again == first and len(db["items"]) == 1
    # Same claim text, different chunk: still the same item, no second row.
    other_chunk = uuid4()
    db["chunks"][other_chunk] = dict(db["chunks"][CHUNK_ID], chunk_id=other_chunk)
    third = _run(file_claim(FakePool(db), task_id, PROPOSAL_TEXT, other_chunk))
    assert third == first and len(db["items"]) == 1


def test_file_claim_seq_continues_project_sequence():
    db, task_id, project_id = _fake_db()
    db["items"].append({"id": uuid4(), "task_id": uuid4(), "project_id": project_id, "seq": 12,
                        "claim_text": "older", "chunk_ids": []})
    item_id = _run(file_claim(FakePool(db), task_id, PROPOSAL_TEXT, CHUNK_ID))
    assert db["items"][-1]["id"] == item_id and db["items"][-1]["seq"] == 13


def test_file_claim_returns_none_when_chunk_unresolvable_or_no_run():
    db, task_id, _ = _fake_db(with_chunk=False)
    assert _run(file_claim(FakePool(db), task_id, PROPOSAL_TEXT, CHUNK_ID)) is None
    assert db["items"] == []
    db, task_id, _ = _fake_db(with_run=False)
    assert _run(file_claim(FakePool(db), task_id, PROPOSAL_TEXT, CHUNK_ID)) is None
    assert db["items"] == []
    assert _run(file_claim(FakePool(db), uuid4(), PROPOSAL_TEXT, CHUNK_ID)) is None
    assert _run(file_claim(FakePool(db), task_id, "[cite: c87c0785-a693-4d5d-ab05-dbe351650626]",
                         CHUNK_ID)) is None


def test_file_claim_accepts_a_connection_directly():
    db, task_id, _ = _fake_db()
    item_id = _run(file_claim(FakeConn(db), task_id, PROPOSAL_TEXT, CHUNK_ID))
    assert item_id is not None and len(db["items"]) == 1
