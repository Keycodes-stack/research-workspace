"""Final document workspace helpers: citation extraction from chat answers."""
from app.routes_final_document import NO_EVIDENCE, extract_citations

FINDINGS = [
    {"seq": 12, "claim_text": "TCP flowlines exceed 120 km", "source_title": "Paper A",
     "doi": "10.1/a", "source_url": None},
    {"seq": 3, "claim_text": "GRE limits temperature", "source_title": "Paper B",
     "doi": None, "source_url": "https://example.org/b"},
]


def test_extracts_used_citations_once():
    answer = "Length is proven [Evidence 012] and again [Evidence 12]; heat [Evidence 003]."
    cites = extract_citations(answer, FINDINGS)
    assert [c["seq"] for c in cites] == [12, 3]
    assert cites[0]["label"] == "Evidence 012"
    assert cites[0]["doi"] == "10.1/a"


def test_unknown_marker_ignored():
    assert extract_citations("Claim [Evidence 999].", FINDINGS) == []


def test_no_evidence_wording_is_plain():
    assert "no evidence" in NO_EVIDENCE.lower()


def test_unwrap_json_answer():
    from app.routes_final_document import unwrap_answer
    raw = '{"reasons": ["Durability unknown [Evidence 058].", "No 50-year data."]}'
    assert unwrap_answer(raw) == "Durability unknown [Evidence 058].\nNo 50-year data."
    assert unwrap_answer("Plain answer.") == "Plain answer."
