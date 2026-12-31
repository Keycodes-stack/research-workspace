"""Auto pipeline backend: WP angles, the standard six template, step statuses, and the
decision synthesis draft. Pure logic only — no database needed."""
import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

from app.pipeline_auto import (
    STANDARD_WORK_PACKAGES, build_decision_draft, derive_step_status, is_decision_wp,
    plan_template,
)
from app.queries import (
    deterministic_queries, generate_queries, preferred_categories, wp_angles,
)
from app.routes_tasks import top_by_api_relevance

TOPIC = "non-metallic composite pipes carbon steel corrosive flowlines"


def test_wp_angles_mapping():
    assert wp_angles("Literature & Technology Research") == ["core", "technical"]
    assert wp_angles("Technical Feasibility") == ["technical", "risk"]
    assert wp_angles("Manufacturing Feasibility") == ["manufacturing", "industry"]
    assert wp_angles("Commercial & Economic Analysis") == ["commercial"]
    assert wp_angles("Risk & Compliance Assessment") == ["standards", "risk"]
    assert wp_angles("Decision & Monitoring") == ["synthesis"]
    # case-insensitive, and an unknown title still gets core + technical
    assert wp_angles("decision and monitoring") == ["synthesis"]
    assert wp_angles("Site Survey") == ["core", "technical"]
    assert wp_angles(None) == ["core", "technical"]
    assert is_decision_wp("Decision & Monitoring")
    assert not is_decision_wp("Literature & Technology Research")


def test_standard_template_titles_and_angles():
    titles = [title for title, _brief in STANDARD_WORK_PACKAGES]
    assert titles == ["Literature & Technology Research", "Technical Feasibility",
                      "Manufacturing Feasibility", "Commercial & Economic Analysis",
                      "Risk & Compliance Assessment", "Decision & Monitoring"]
    assert [wp_angles(t) for t in titles] == [
        ["core", "technical"], ["technical", "risk"], ["manufacturing", "industry"],
        ["commercial"], ["standards", "risk"], ["synthesis"]]
    assert all(brief.strip() for _title, brief in STANDARD_WORK_PACKAGES)


def test_plan_template_is_idempotent_and_case_insensitive():
    to_create, existing = plan_template([])
    assert [t for t, _b in to_create] == [t for t, _b in STANDARD_WORK_PACKAGES]
    assert existing == []

    to_create, existing = plan_template(["literature & technology research", "DECISION & MONITORING", "Other WP"])
    assert [t for t, _b in to_create] == ["Technical Feasibility",
                                          "Manufacturing Feasibility",
                                          "Commercial & Economic Analysis", "Risk & Compliance Assessment"]
    assert existing == ["literature & technology research", "DECISION & MONITORING"]  # as stored

    to_create, existing = plan_template([t for t, _b in STANDARD_WORK_PACKAGES])
    assert to_create == [] and len(existing) == 6


def test_deterministic_queries_focus_on_angles():
    commercial = deterministic_queries(TOPIC, angles=["commercial"])
    assert len(commercial) == 2                       # core + commercial facet only
    assert "cost" in commercial[1]
    assert not any("standards" in q or "manufacturing" in q for q in commercial)

    risk = deterministic_queries(TOPIC, angles=wp_angles("Risk & Compliance Assessment"))
    assert len(risk) == 3                             # core + standards + risk
    assert any("standards" in q for q in risk) and any("risks" in q for q in risk)

    # synthesis searches nothing beyond the core query; no angles keeps the old behaviour
    assert len(deterministic_queries(TOPIC, angles=["synthesis"])) == 1
    assert deterministic_queries(TOPIC) == deterministic_queries(TOPIC, angles=None)
    assert len(deterministic_queries(TOPIC)) > len(commercial)


def test_generate_queries_prompt_and_fallback_use_angles():
    seen = {}

    class LLM:
        async def complete(self, system, user):
            seen["user"] = user
            return '["composite pipe lifecycle cost", "RTP capex opex comparison"]'

    qs = asyncio.run(generate_queries(TOPIC, llm=LLM(), angles=["commercial"]))
    assert "cost and economics" in seen["user"]
    assert "standards" not in seen["user"] and "manufacturing" not in seen["user"]
    assert qs[0] == deterministic_queries(TOPIC, angles=["commercial"])[0]  # core kept first
    assert any("lifecycle cost" in q for q in qs)

    class BadLLM:
        async def complete(self, system, user):
            raise RuntimeError("down")

    qs = asyncio.run(generate_queries(TOPIC, llm=BadLLM(), angles=["standards", "risk"]))
    assert qs == deterministic_queries(TOPIC, angles=["standards", "risk"])

    # synthesis never asks the model
    class ExplodingLLM:
        async def complete(self, system, user):
            raise AssertionError("model must not be asked for synthesis")

    assert len(asyncio.run(generate_queries(TOPIC, llm=ExplodingLLM(),
                                            angles=["synthesis"]))) == 1


def test_preferred_categories_and_light_weighting():
    assert preferred_categories(["manufacturing", "industry"]) == ["manufacturer", "industry"]
    assert preferred_categories(["commercial"]) == ["commercial"]
    assert preferred_categories(["synthesis"]) == []
    assert preferred_categories(None) == []

    def paper(title, relevance, category):
        return SimpleNamespace(title=title, doi=None, pdf_url=None, abstract="a",
                               relevance=relevance, category=category)

    papers = [paper("Academic paper", 0.60, "academic"),
              paper("Commercial report", 0.59, "commercial"),
              paper("Far behind commercial", 0.50, "commercial")]
    # the bonus only reorders near ties: 0.59 + 0.02 passes 0.60, 0.50 stays last
    picked = top_by_api_relevance(papers, set(), set(), preferred_categories=["commercial"])
    assert [p.title for p in picked] == ["Commercial report", "Academic paper",
                                         "Far behind commercial"]
    # without a preference the relevance order is untouched
    picked = top_by_api_relevance(papers, set(), set())
    assert [p.title for p in picked] == ["Academic paper", "Commercial report",
                                         "Far behind commercial"]


def test_derive_step_status_research_packages():
    t0 = datetime(2026, 12, 30, tzinfo=timezone.utc)
    # no pipeline: mirror the evidence run
    assert derive_step_status("Literature & Technology Research", None) == "not_started"
    assert derive_step_status("Literature & Technology Research", "complete") == "complete"
    # running pipeline: not reached yet is queued, even with an old finished run
    assert derive_step_status("Commercial & Economic Analysis", "complete", pipeline_status="running",
                              run_started_at=t0 - timedelta(hours=1),
                              pipeline_started_at=t0) == "queued"
    # already run by this pipeline: its own result shows
    assert derive_step_status("Literature & Technology Research", "failed", pipeline_status="running",
                              run_started_at=t0 + timedelta(minutes=5),
                              pipeline_started_at=t0) == "failed"
    assert derive_step_status("Technical Feasibility", "running", pipeline_status="running",
                              is_current=True) == "running"
    assert derive_step_status("Technical Feasibility", None, pipeline_status="running",
                              is_current=True) == "running"
    assert derive_step_status("Risk & Compliance Assessment", "waiting",
                              pipeline_status="complete") == "waiting"


def test_derive_step_status_decision_package():
    title = "Decision & Monitoring"
    assert derive_step_status(title, None) == "not_started"
    assert derive_step_status(title, None, pipeline_status="running") == "queued"
    assert derive_step_status(title, None, pipeline_status="running",
                              is_current=True) == "synthesis"
    assert derive_step_status(title, None, pipeline_status="complete",
                              has_decision_draft=True) == "complete"
    assert derive_step_status(title, None, pipeline_status="failed",
                              is_current=True) == "failed"


def _items(n_verified=6, n_pending=0):
    items = [{"id": uuid4(), "status": "verified", "confirmed": True}
             for _ in range(n_verified)]
    items += [{"id": uuid4(), "status": "pending", "confirmed": False}
              for _ in range(n_pending)]
    return items


def test_decision_synthesis_draft_never_plain_go():
    draft = build_decision_draft(_items(), unread_signals=0, incomplete=[])
    assert draft["recommendation"] == "conditional_go"  # capped: no internal data / lab
    assert draft["summary"].startswith("Conditional Go (draft")
    assert len(draft["evidence_ids"]) == 6
    assert any("lab" in r["detail"] for r in draft["risks"])


def test_decision_synthesis_mentions_failed_packages():
    incomplete = [{"title": "Commercial & Economic Analysis", "status": "failed"},
                  {"title": "Risk & Compliance Assessment", "status": "waiting"}]
    draft = build_decision_draft(_items(4), unread_signals=1, incomplete=incomplete)
    assert "Commercial & Economic Analysis (failed)" in draft["summary"]
    assert "Risk & Compliance Assessment (waiting)" in draft["summary"]
    assert draft["risks"][0]["risk"] == "Work packages that did not finish"
    assert "Commercial & Economic Analysis" in draft["risks"][0]["detail"]


def test_decision_synthesis_with_no_findings_is_no_go():
    draft = build_decision_draft([], unread_signals=0,
                                 incomplete=[{"title": "Literature & Technology Research", "status": "failed"}])
    assert draft["recommendation"] == "no_go"
    assert draft["evidence_ids"] == []
    assert "Literature & Technology Research (failed)" in draft["summary"]


def test_template_briefs_reference_exact_question():
    from app.pipeline_auto import RESEARCH_QUESTION
    assert RESEARCH_QUESTION == (
        "Can non-metallic provide a technically and commercially viable alternative to "
        "carbon steel for corrosive flowline services, and can they be manufactured "
        "completely within the UAE?")
    assert all(RESEARCH_QUESTION in brief for _t, brief in STANDARD_WORK_PACKAGES)


def test_format_prior_context_top_findings_short():
    from app.pipeline_auto import format_prior_context
    assert format_prior_context([]) is None
    findings = [{"wp_title": "Literature & Technology Research", "claim_text": "Composite pipes resist corrosion."},
                {"wp_title": "Technical Feasibility", "claim_text": "x " * 200}]
    out = format_prior_context(findings)
    lines = out.splitlines()
    assert lines[0] == "- [Literature & Technology Research] Composite pipes resist corrosion."
    assert len(lines[1]) <= len("- [Technical Feasibility] ") + 220
    many = [{"wp_title": "WP", "claim_text": f"claim {i}"} for i in range(15)]
    assert len(format_prior_context(many).splitlines()) == 10


def test_generate_queries_context_reaches_model_prompt():
    seen = {}

    class LLM:
        async def complete(self, system, user):
            seen["user"] = user
            return '["composite pipe UAE manufacturing capacity"]'

    asyncio.run(generate_queries(
        TOPIC, llm=LLM(), angles=["manufacturing", "industry"],
        context="- [Literature & Technology Research] Composite pipes resist corrosion."))
    assert "Composite pipes resist corrosion" in seen["user"]
    assert "already known" in seen["user"]


def test_derive_current_stage_seven_stages():
    from app.pipeline_auto import derive_current_stage
    assert derive_current_stage("not_started") is None
    assert derive_current_stage("queued", decision=True) is None
    assert derive_current_stage("running", ["Step 1/7 Research Topic: x",
                                            "Step 3/7 API calls: OpenAlex"]) == \
        {"stage": 3, "label": "API calls"}
    assert derive_current_stage("running", []) == {"stage": 1, "label": "Research Topic"}
    assert derive_current_stage("complete") == {"stage": 7, "label": "Evidence storage"}
    assert derive_current_stage("synthesis", decision=True) == \
        {"stage": 6, "label": "AI analysis"}


def test_stage_message_labels():
    from app.routes_tasks import STAGE_LABELS, stage_message
    assert [STAGE_LABELS[i] for i in range(1, 8)] == [
        "Research Topic", "Generate multiple targeted queries", "API calls",
        "Document collection", "Document processing", "AI analysis", "Evidence storage"]
    assert stage_message(2, "a | b") == \
        "Step 2/7 Generate multiple targeted queries: a | b"
    assert stage_message(7, "3 finding(s)") == "Step 7/7 Evidence storage: 3 finding(s)"


def test_deterministic_final_document_sections_and_evidence():
    from app.pipeline_auto import deterministic_final_document
    items = [{"id": uuid4(), "seq": 1, "status": "verified", "confirmed": True,
              "claim_text": "Composite pipes resist corrosion in flowlines.",
              "source_title": "A paper", "doi": "10.1000/xyz", "source_url": None,
              "wp_title": "Literature & Technology Research"}]
    draft = build_decision_draft(items, 0, [{"title": "Commercial & Economic Analysis", "status": "failed"}])
    packages = [{"title": t, "code": f"WP-{i}", "papers_read": 3}
                for i, (t, _b) in enumerate(STANDARD_WORK_PACKAGES, start=1)]
    doc = deterministic_final_document(draft, items, packages,
                                       [{"title": "Commercial & Economic Analysis", "status": "failed"}])
    for section in ("## Research report", "## Contents", "Executive summary",
                    "Research methodology", "Material comparison",
                    "Manufacturing assessment", "Financial assessment",
                    "Risk register", "Decision report", "Monitoring",
                    "Limitations & evidence gaps", "References",
                    "Appendix: evidence index"):
        assert section in doc
    assert "Evidence 001" in doc and "https://doi.org/10.1000/xyz" in doc
    assert str(items[0]["id"]) not in doc  # no system ids in a research report
    assert "Commercial & Economic Analysis (failed)" in doc
    assert "No-Go (draft" in doc or "Conditional Go (draft" in doc
    assert "Recommendation: Go" not in doc.replace("Conditional Go", "").replace("No-Go", "")


def test_suggestions_deterministic_and_parse():
    from app.suggestions import deterministic_suggestions, parse_suggestions
    out = deterministic_suggestions("Can composite pipes replace carbon steel?",
                                    ["Composite pipes resist corrosion."])
    assert len(out) == 2 and all(s.endswith("?") for s in out)
    assert any("carbon steel" in s for s in out)
    empty = deterministic_suggestions("What about pressure limits?", [])
    assert len(empty) == 2
    parsed = parse_suggestions('["What about H2S limits", "What about H2S limits?", "short"]',
                               "Can composite pipes replace carbon steel?")
    assert parsed == ["What about H2S limits?"]
    assert parse_suggestions("not json", "q") == []


def test_provider_and_category_selection_settings():
    from app.research_settings import (
        ResearchSettings, defaults, normalize_research_settings, scholarly_search_enabled,
    )
    from app.retrieval.pipeline import normalize_providers
    d = defaults()
    assert d["providers"] == ["openalex", "europepmc", "crossref", "semantic_scholar", "public_web"]
    assert d["categories"] == ["academic", "standards", "industry", "manufacturer",
                               "commercial"]
    # old stored settings gain the defaults
    old = normalize_research_settings({"evidence_scope": "api"})
    assert old["providers"] == d["providers"] and old["categories"] == d["categories"]
    # unknown provider/category rejected (no Google Scholar provider exists)
    for bad in ({"providers": ["google_scholar"]}, {"categories": ["news"]}):
        try:
            ResearchSettings(**bad)
            raise AssertionError(f"{bad} must be rejected")
        except ValueError:
            pass
    # unpaywall alone never enables a search; no providers means no online search
    base = {"repo_ids": ["r1"]}
    assert scholarly_search_enabled({**base, "providers": ["unpaywall"]}) is False
    assert scholarly_search_enabled({**base, "providers": []}) is False
    assert scholarly_search_enabled({**base, "providers": ["crossref"]}) is True
    assert scholarly_search_enabled(base) is True  # pre-selection stored settings
    assert normalize_providers(None) == {"openalex", "europepmc", "crossref",
                                         "semantic_scholar", "public_web"}
    assert normalize_providers(["europe_pmc", "unpaywall", "google_scholar"]) == \
        {"europepmc", "unpaywall"}
    assert normalize_providers([]) == set()
