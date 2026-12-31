"""The final document is a proper research report: title page, contents, methodology
with real counts, one chapter per work package, references, appendix. No fake data."""
from uuid import uuid4

from app.pipeline_auto import build_decision_draft, deterministic_final_document


def _doc():
    items = [{"id": uuid4(), "seq": 1, "status": "verified", "confirmed": True,
              "claim_text": "RTP composite pipe resists corrosion in sour service.",
              "quote": "no corrosion after 5 years", "technology": "RTP",
              "operating_conditions": "100 bar; H2S", "confidence": "high",
              "found_by": ["model_a", "model_b"], "source_title": "A paper",
              "doi": "10.1000/xyz", "source_url": None,
              "wp_title": "Technical Feasibility"}]
    draft = build_decision_draft(items, 0, [])
    packages = [
        {"title": "Technical Feasibility", "code": "WP-2", "papers_read": 8,
         "brief": "Assess technical performance.", "run_status": "complete",
         "run_queries": [{"angle": "technical", "query": "RTP sour service limits"}],
         "run_models": {"model_a": {"label": "Compat cohere/command-a-plus"},
                        "model_b": {"label": "Gemini gemini-3.5-flash-lite"}},
         "run_statement": "Both models agree on corrosion resistance."},
        {"title": "Decision & Monitoring", "code": "WP-6", "papers_read": 0},
    ]
    sources = [{"title": "A paper", "authors": ["Smith, J."], "venue": "SPE Journal",
                "year": 2024, "doi": "10.1000/xyz", "source_url": None,
                "origin": "openalex", "category": "academic", "provider": "openalex"}]
    project = {"name": "ADNOC Demo", "code": "P-004",
               "meta": {"objective": "Can composite pipes replace carbon steel?"}}
    return deterministic_final_document(
        draft, items, packages, [], monitoring={"unread_signals": 0},
        project=project, sources=sources)


def test_research_report_structure_and_real_counts():
    doc = _doc()
    assert doc.startswith("# ADNOC Demo")
    assert "Can composite pipes replace carbon steel?" in doc
    assert "## Contents" in doc and "1. Executive summary" in doc
    assert "## 2. Research methodology" in doc
    assert "| Sources reviewed | 8 |" in doc
    assert "| Targeted queries generated | 1 |" in doc
    assert "Compat cohere/command-a-plus" in doc
    assert "Gemini gemini-3.5-flash-lite" in doc
    assert "| Academic | 1 | 30–50 | below |" in doc
    assert "| Standards | 0 | 8–15 | below |" in doc
    # work package chapter with objective, queries, detailed finding
    assert "WP-2 — Technical Feasibility" in doc
    assert "Assess technical performance." in doc
    assert "RTP sour service limits" in doc
    assert "Independently corroborated" in doc
    assert "Model A" not in doc and "Judge" not in doc
    assert "no corrosion after 5 years" in doc
    # references numbered with DOI, appendix with evidence id
    assert "[1] Smith, J. (2024). A paper. SPE Journal. https://doi.org/10.1000/xyz" in doc
    assert "Appendix: evidence index" in doc and "Evidence 001" in doc
    assert "Recommendation: Go" not in doc.replace("Conditional Go", "").replace("No-Go", "")
