"""Persisting each research run's dual-model drafts (migration 026): pure logic, no database.

Covers the write path (DualResult -> the four JSONB values _finish stores) and the read path
(stored records -> the ModelBreakdown shape the task-evidence endpoint returns), including the
one deliberate gap versus the Ask endpoint: purged claims are not listed, only counted (see
test_stored_breakdown_counts_purged_claims_without_listing_them).
"""
import json
from dataclasses import asdict
from uuid import uuid4

from app.evidence import _chunk_meta_from_rows, _dual_breakdown, _dual_chunk_ids, dual_values
from app.orchestration.engine import DualResult
from app.orchestration.schema import Claim
from app.routes_tasks import _model_breakdown
from app.verification.verifier import ClaimCheck

C1, C2, C3 = uuid4(), uuid4(), uuid4()


def record(model, status, claims, purged=0, notes=None, issues=None):
    return {"purged": purged, "model": model, "status": status, "elapsed_ms": 1200,
            "claims": claims, "notes": notes, "issues": issues or [], "raw": ['{"status": "answered"}']}


def claim(text, cids, quote="q", verified=True, kind="exact"):
    return asdict(Claim(text=text, chunk_ids=cids, aliases=["C1"], quote=quote, verified=verified,
                        match_kind=kind if verified else None, match_score=1.0 if verified else 0.0,
                        seals={c: "sha" for c in cids} if verified else {}))


def dual(**kw):
    base = {"kind": "consensus", "reason": "models_agree",
            "model_a": record("Mistral mistral-small-latest", "answered",
                              [claim("A says x", [C1])]),
            "model_b": record("Groq llama-3.3-70b-versatile", "answered",
                              [claim("B says x", [C2])], purged=1,
                              issues=["claim 1 purged: quote_not_found"]),
            "judge": {"verdict": {"a_claims": [], "conflicts": [], "statement": "agree"},
                      "raw": ['{"statement": "agree"}']},
            "disagreement": None}
    base.update(kw)
    return DualResult(**base)


def test_dual_values_are_json_text_with_string_chunk_ids():
    values = dual_values(dual())
    assert set(values) == {"model_a", "model_b", "judge", "disagreement"}
    assert values["disagreement"] is None                     # agreed: no disagreement stored
    a = json.loads(values["model_a"])
    assert a["claims"][0]["chunk_ids"] == [str(C1)]           # UUIDs become strings
    assert a["claims"][0]["seals"] == {str(C1): "sha"}        # UUID dict keys become strings
    assert json.loads(values["judge"])["verdict"]["statement"] == "agree"
    assert json.loads(values["model_b"])["purged"] == 1


def test_dual_values_are_all_null_when_no_dual_result():
    assert dual_values(None) == {"model_a": None, "model_b": None, "judge": None, "disagreement": None}


def test_dual_values_are_all_null_when_no_model_ran():
    # run_dual's no-chunks early return: empty records mean no model ran.
    r = DualResult("insufficient_evidence", "no_source_chunks")
    assert dual_values(r) == {"model_a": None, "model_b": None, "judge": None, "disagreement": None}


def test_stored_breakdown_matches_the_ask_mapping_for_surviving_claims():
    values = dual_values(dual())
    stored_a, stored_b = json.loads(values["model_a"]), json.loads(values["model_b"])
    m = _dual_breakdown(stored_a, stored_b)
    assert m["model_a"]["verified"] == 1 and m["model_a"]["purged"] == 0
    assert m["model_b"]["verified"] == 1 and m["model_b"]["purged"] == 1
    assert m["model_a"]["status"] == "answered"
    assert m["model_b"]["claims"][0] == {"text": "B says x", "quote": "q", "verified": True, "reason": "ok",
                                         "match_kind": "exact", "chunk_ids": [str(C2)]}


def test_stored_breakdown_counts_purged_claims_without_listing_them():
    """The Ask mapping lists a purged claim (from the live ClaimChecks); the stored records cannot —
    verify_answer drops purged claims before the record is built, so only the count survives. The two
    mappings must agree on the counts and on every surviving claim."""
    checks = {"model_a": [ClaimCheck(1, True, "ok", "exact", 1.0, "A says x", "q", [C1])],
              "model_b": [ClaimCheck(1, True, "ok", "exact", 1.0, "B says x", "q", [C2]),
                          ClaimCheck(2, False, "quote_not_found", None, 0.0, "B says y", "missing", [C3])]}
    live = _model_breakdown(DualResult("consensus", "models_agree", checks=checks,
                                       model_a=record("a", "answered", [claim("A says x", [C1])]),
                                       model_b=record("b", "answered", [claim("B says x", [C2])], purged=1)))
    from fastapi.encoders import jsonable_encoder
    live = jsonable_encoder(live)      # the Ask payload is encoded before it reaches the frontend
    values = dual_values(dual())
    stored = _dual_breakdown(json.loads(values["model_a"]), json.loads(values["model_b"]))
    for key in ("model_a", "model_b"):
        assert (stored[key]["verified"], stored[key]["purged"]) == \
               (live[key]["verified"], live[key]["purged"])
        assert stored[key]["claims"] == [c for c in live[key]["claims"] if c["verified"]]
    assert [c["text"] for c in live["model_b"]["claims"]] == ["B says x", "B says y"]   # Ask lists the purged one
    assert [c["text"] for c in stored["model_b"]["claims"]] == ["B says x"]


def test_breakdown_is_empty_when_nothing_was_stored():
    assert _dual_breakdown(None, None) == {}
    assert _dual_breakdown({}, {}) == {}


def test_chunk_ids_cover_model_claims_and_the_disagreement():
    disagreement = {"reason": "conflicting_claims",
                    "conflicts": [{"topic": "Values differ",
                                   "position_a": {"text": "a", "chunk_ids": [str(C1)]},
                                   "position_b": {"text": "b", "chunk_ids": [str(C3)]},
                                   "explanation": "x", "detected_by": "numeric"}],
                    "model_a_claims": [{"text": "a", "chunk_ids": [str(C1)]}],
                    "model_b_claims": [{"text": "b", "chunk_ids": [str(C2)]}]}
    a = {"claims": [{"chunk_ids": [str(C1), str(C2)]}]}
    assert _dual_chunk_ids(a, None, disagreement) == [str(C1), str(C2), str(C3)]
    assert _dual_chunk_ids(None, None, None) == []


def test_chunk_meta_matches_the_ask_chunks_shape():
    rows = {C1: {"title": "Smith 2024", "filename": None, "doi": "10.1/x", "source_id": uuid4(),
                 "origin": "openalex", "source_url": None, "in_library": True,
                 "page_start": 3, "page_end": 4, "sha256": "abc", "text": "passage"}}
    meta = _chunk_meta_from_rows(rows)
    assert meta[str(C1)] == {"label": "Smith 2024, doi:10.1/x", "source_id": str(rows[C1]["source_id"]),
                             "filename": None, "doi": "10.1/x", "origin": "openalex",
                             "url": "https://doi.org/10.1/x", "in_library": True,
                             "page_start": 3, "page_end": 4, "sha256": "abc", "text": "passage"}
    assert _chunk_meta_from_rows({}) == {}
