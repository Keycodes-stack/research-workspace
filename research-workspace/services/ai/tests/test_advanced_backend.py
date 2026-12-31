"""Advanced backend: category sources/targets, 8-WP template, deliverable final document,
signal assessment backfill, knowledge sources, panel comparison, knowledge graph,
boundaries/limitations and the recommendation shape. Pure logic + fake pools, no DB."""
import asyncio
import json
from types import SimpleNamespace
from uuid import uuid4

from app.categories import SOURCE_TARGETS, category_progress, classify_source
from app.insights import (
    LIMITATION_CHALLENGES, boundary_status, knowledge_graph, material_comparison,
    panel_comparison_rows, recommendation_out,
)
from app.pipeline_auto import (
    FEASIBILITY8_WORK_PACKAGES, RESEARCH_QUESTION, STANDARD_WORK_PACKAGES,
    build_decision_draft, deterministic_final_document, plan_template,
)
from app.queries import category_queries, deterministic_queries, wp_angles
from app.routes_monitoring import parse_final_document
from app.routes_tasks import top_by_api_relevance

TOPIC = "non-metallic composite pipes carbon steel corrosive flowlines UAE"


def test_classification_names_real_documents():
    assert classify_source("Qualification of spoolable pipe to API 15S") == "standards"
    assert classify_source("API 15SA composite pipe") == "standards"
    assert classify_source("GRP piping design ISO 14692") == "standards"
    assert classify_source("Thermoplastic composite pipe ISO 20144") == "standards"
    assert classify_source("DNV-ST-F101 submarine pipeline systems") == "standards"
    assert classify_source("ASTM D2996 filament wound pipe") == "standards"
    assert classify_source("RTP pipe datasheet 100 bar", venue="Manufacturer") == "manufacturer"
    assert classify_source("Supplier case study: GRE flowline") == "manufacturer"
    assert classify_source("SPE-123456-MS field trial of TCP in sour service") == "industry"
    assert classify_source("Operator experience with composite flowlines",
                           venue="SPE Annual Technical Conference") == "industry"
    assert classify_source("Techno-economic analysis of composite vs steel") == "commercial"
    assert classify_source("Lifecycle cost of non-metallic flowlines") == "commercial"
    assert classify_source("Energy outlook", url="https://www.eia.gov/outlooks") == "commercial"
    assert classify_source("Permeation in thermoplastic composites",
                           venue="Composites Part B") == "academic"
    # abstract strong signals
    assert classify_source("Composite pipes review",
                           abstract="Qualification to API 15S is discussed.") == "standards"
    assert classify_source("Composite pipes review",
                           abstract="A techno-economic analysis is presented.") == "commercial"


def test_category_queries_target_each_category():
    queries = dict(category_queries(TOPIC))
    assert set(queries) == {"academic", "standards", "manufacturer", "industry", "commercial"}
    assert "API 15S" in queries["standards"] and "ISO 14692" in queries["standards"]
    assert "datasheet" in queries["manufacturer"]
    assert "SPE" in queries["industry"] and "OnePetro" in queries["industry"]
    assert "lifecycle cost" in queries["commercial"] and "World Bank" in queries["commercial"]
    # deterministic angle queries carry the same targeted wording
    standards = deterministic_queries(TOPIC, angles=["standards", "risk"])
    assert any("API 15S" in q for q in standards)
    commercial = deterministic_queries(TOPIC, angles=["commercial"])
    assert any("lifecycle cost" in q for q in commercial)


def test_targets_and_progress():
    assert SOURCE_TARGETS == {
        "academic": {"min": 30, "max": 50}, "standards": {"min": 8, "max": 15},
        "industry": {"min": 10, "max": 15}, "manufacturer": {"min": 5, "max": 10},
        "commercial": {"min": 5, "max": 10}}
    progress = category_progress({"academic": 40, "standards": 0, "commercial": 12})
    assert progress["academic"]["status"] == "within"
    assert progress["standards"] == {"count": 0, "min": 8, "max": 15,
                                      "status": "below", "remaining_to_min": 8}
    assert progress["commercial"]["status"] == "above"
    assert progress["industry"]["count"] == 0


def test_preferred_category_reserve_in_picking():
    def paper(title, relevance, category):
        return SimpleNamespace(title=title, doi=None, pdf_url=None, abstract="a",
                               relevance=relevance, category=category)
    papers = [paper(f"Academic {i}", 0.90 - i * 0.01, "academic") for i in range(10)]
    papers.append(paper("API 15S qualification", 0.86, "standards"))
    papers.append(paper("Far standards", 0.60, "standards"))
    picked = top_by_api_relevance(papers, set(), set(), n=10,
                                  preferred_categories=["standards"])
    titles = [p.title for p in picked]
    assert "API 15S qualification" in titles      # reserved: close to the best
    assert "Far standards" not in titles          # too far below: relevance still rules
    assert len(picked) == 10


def test_feasibility8_template_and_angles():
    titles = [t for t, _b in FEASIBILITY8_WORK_PACKAGES]
    assert titles == ["Literature & Technology Research", "Technical Feasibility",
                      "Standards & Qualification", "Manufacturing Feasibility",
                      "UAE Supply Chain & Localization", "Commercial & Economic Analysis",
                      "Risk & Compliance Assessment", "Decision & Monitoring"]
    assert all(RESEARCH_QUESTION in brief for _t, brief in FEASIBILITY8_WORK_PACKAGES)
    briefs = dict(FEASIBILITY8_WORK_PACKAGES)
    assert "API 15S" in briefs["Standards & Qualification"]
    assert "ISO 14692" in briefs["Standards & Qualification"]
    assert "UAE" in briefs["UAE Supply Chain & Localization"]
    assert wp_angles("Standards & Qualification") == ["standards", "risk"]
    assert wp_angles("UAE Supply Chain & Localization") == ["manufacturing", "commercial"]
    # 6-WP still the default; 8-WP adds only the two extra packages to an existing six
    to_create, existing = plan_template([t for t, _b in STANDARD_WORK_PACKAGES],
                                        "feasibility8")
    assert [t for t, _b in to_create] == ["Standards & Qualification",
                                          "UAE Supply Chain & Localization"]
    assert len(existing) == 6
    to_create, _ = plan_template([], "feasibility6")
    assert len(to_create) == 6
    try:
        plan_template([], "feasibility9")
        raise AssertionError("unknown template must be rejected")
    except ValueError:
        pass


def _finding(seq, claim, status="verified", confirmed=True, wp="Technical Feasibility", **kw):
    return {"id": uuid4(), "seq": seq, "status": status, "confirmed": confirmed,
            "claim_text": claim, "source_title": "A paper", "doi": None,
            "source_url": None, "wp_title": wp, "found_by": ["model_a", "model_b"], **kw}


def test_final_document_deliverables_gaps_and_panel_table():
    items = [_finding(1, "RTP composite pipe resists corrosion at 100 bar in sour H2S service.",
                      operating_conditions="100 bar; H2S")]
    draft = build_decision_draft(items, 2, [])
    packages = [{"title": t, "code": f"WP-{i}", "papers_read": 3}
                for i, (t, _b) in enumerate(FEASIBILITY8_WORK_PACKAGES, start=1)]
    rows = panel_comparison_rows(
        {"model_a": {"claims": [{"text": "RTP resists corrosion in H2S service",
                                 "verified": True, "chunk_ids": ["c1"]}]},
         "model_b": {"claims": [{"text": "RTP resists corrosion in sour H2S service",
                                 "verified": True, "chunk_ids": ["c1"]}]},
         "disagreement": None}, items)
    doc = deterministic_final_document(
        draft, items, packages, [], comparison_rows=rows,
        monitoring={"unread_signals": 2, "source_categories": {"academic": 40}})
    for section in ("## Research report", "## Contents", "Executive summary",
                    "Research methodology", "Material comparison",
                    "Manufacturing assessment", "Financial assessment",
                    "Risk register", "Decision report", "Monitoring",
                    "Limitations & evidence gaps", "References",
                    "Appendix: evidence index",
                    "Independent review comparison", "### Operating boundaries"):
        assert section in doc, section
    assert "supported_by_both" in doc and "Verify sources" in doc
    assert "Evidence gap" in doc                       # manufacturing/financial have no findings
    assert "Paywalled papers" in doc and "Manufacturer bias" in doc
    assert "| Academic | 40 | 30–50 | within |" in doc
    assert "| Standards | 0 | 8–15 | below |" in doc
    assert "Recommendation: Go" not in doc.replace("Conditional Go", "").replace("No-Go", "")
    # parsed back into the frontend's labelled fields
    parsed = parse_final_document(doc)
    assert "material_comparison" in parsed and "risk_register" in parsed
    assert "evidence_index" in parsed and "limitations" in parsed


def test_panel_rows_statuses_from_stored_run():
    run = {
        "model_a": {"claims": [
            {"text": "Composite pipe permeation increases with temperature",
             "verified": True, "chunk_ids": ["c1"]},
            {"text": "GRE joints are the main leak risk in field service",
             "verified": True, "chunk_ids": ["c2"]},
            {"text": "Composite pipe lasts 100 years everywhere",
             "verified": False, "chunk_ids": []},
        ]},
        "model_b": {"claims": [
            {"text": "Permeation of composite pipe increases with temperature",
             "verified": True, "chunk_ids": ["c1"]},
            {"text": "Lifecycle cost is lower than carbon steel",
             "verified": True, "chunk_ids": ["c3"]},
        ]},
        "disagreement": {"conflicts": [{
            "topic": "Pressure limits",
            "position_a": {"text": "RTP is limited to 100 bar"},
            "position_b": {"text": "RTP operates at 200 bar"},
            "explanation": "Different pipe classes."}]},
    }
    rows = panel_comparison_rows(run, [])
    by_status = {}
    for row in rows:
        by_status.setdefault(row["evidence_status"], []).append(row)
    assert by_status["contradictory"][0]["topic"] == "Pressure limits"
    assert by_status["contradictory"][0]["action"] == "Investigate"
    assert len(by_status["supported_by_both"]) == 1
    assert {r["model_a"][:3] for r in by_status["only_one"]} == {"GRE", ""}
    assert by_status["unsupported"][0]["action"] == "Investigate"
    # findings fallback when no model records are stored
    rows = panel_comparison_rows({}, [
        _finding(1, "Composite resists corrosion"),
        _finding(2, "Pending claim", status="pending", confirmed=False, found_by=["model_a"]),
        _finding(3, "Unverified passage", status="pending", confirmed=False, found_by=[]),
    ])
    assert [r["evidence_status"] for r in rows] == [
        "supported_by_both", "only_one", "unsupported"]


def test_boundaries_and_material_comparison_gaps():
    items = [_finding(1, "RTP operates at 100 bar and 65 °C in H2S sour service.",
                      operating_conditions="100 bar; 65 °C; H2S")]
    boundaries = {b["parameter"]: b for b in boundary_status(items)}
    assert boundaries["pressure"]["status"] == "evidence_found"
    assert boundaries["temperature"]["status"] == "evidence_found"
    assert boundaries["h2s_co2"]["status"] == "evidence_found"
    assert boundaries["diameter"]["status"] == "evidence_gap"
    assert boundaries["uae_infrastructure"]["status"] == "evidence_gap"
    assert "must not be assumed" in boundaries["diameter"]["note"]
    rows = {r["criterion"]: r for r in material_comparison(items)}
    assert rows["Pressure capability"]["status"] == "partial"  # composite only
    assert "Evidence gap" in rows["Pressure capability"]["carbon_steel"]
    assert rows["Lifecycle cost"]["status"] == "evidence_gap"


def test_limitations_register_complete():
    challenges = [row["challenge"] for row in LIMITATION_CHALLENGES]
    assert challenges == ["Paywalled papers", "Standards licensing", "Missing technical data",
                          "Different testing conditions", "Limited ADNOC specifications",
                          "API rate limits", "Duplicate research", "Outdated standards",
                          "Manufacturer bias"]
    assert all(row["severity"] in ("high", "medium") for row in LIMITATION_CHALLENGES)
    assert all(row["system_did"] and row["remaining"] for row in LIMITATION_CHALLENGES)


def test_knowledge_graph_links_entities():
    source_id, manufacturer_id = uuid4(), uuid4()
    sources = [
        {"id": source_id, "title": "RTP permeation study", "abstract": "carbon steel comparison",
         "venue": "Polymers", "year": 2024, "doi": "10.1/x", "source_url": None,
         "category": "academic"},
        {"id": manufacturer_id, "title": "GRE pipe datasheet", "abstract": "",
         "venue": "Acme Pipes", "year": 2025, "doi": None, "source_url": "https://x",
         "category": "manufacturer"},
    ]
    findings = [_finding(1, "RTP resists corrosion better than carbon steel",
                         source_id=source_id, technology="RTP (reinforced thermoplastic pipe)")]
    graph = knowledge_graph(sources, findings,
                            [{"code": "WP-1", "title": "Technical Feasibility"}])
    types = {n["type"] for n in graph["nodes"]}
    assert {"technology", "source", "manufacturer", "finding", "work_package"} <= types
    edge_types = {e["type"] for e in graph["edges"]}
    assert {"cites", "about", "mentions", "found_in"} <= edge_types
    manufacturer = next(n for n in graph["nodes"] if n["type"] == "manufacturer")
    assert manufacturer["label"] == "Acme Pipes"
    assert graph["counts"]["finding"] == 1


def test_recommendation_shape():
    out = recommendation_out("conditional_go")
    assert out["value"] == "conditional_go" and out["label"] == "Conditional Go"
    assert [o["value"] for o in out["options"]] == ["go", "conditional_go", "no_go"]
    assert [o["current"] for o in out["options"]] == [False, True, False]
    assert recommendation_out(None)["value"] is None
    assert recommendation_out("bogus")["value"] is None


def test_signal_backfill_assesses_unassessed():
    from app.monitoring import backfill_assessments

    signal_id = uuid4()
    updates = []

    class FakePool:
        async def fetch(self, sql, *args):
            assert "assessment IS NULL" in sql
            return [{"id": signal_id, "title": "New GRE field trial",
                     "detail": "Two years sour service.", "affected_item_ids": []}]

        async def fetchval(self, sql, *args):
            return 0

        async def execute(self, sql, *args):
            updates.append((sql, args))

    class LLM:
        name = "model_a:test"

        async def complete(self, system, user):
            return json.dumps({"summary": "Field trial supports GRE", "impact": "",
                               "severity": "medium", "relevance": "direct",
                               "confidence": "high"})

    out = asyncio.run(backfill_assessments(FakePool(), uuid4(), [LLM()], "ADNOC", "obj", []))
    assert out == {"backfilled": 1, "unassessed_remaining": 0}
    assert updates and "assessed_at=now()" in updates[0][0]
    # no models: nothing assessed, remaining reported honestly
    out = asyncio.run(backfill_assessments(FakePool(), uuid4(), None, "ADNOC", "obj", []))
    assert out["backfilled"] == 0


def test_knowledge_sources_member_scoped_and_filtered():
    from app.routes_sources import knowledge_sources
    from fastapi import HTTPException

    project_id, source_id = uuid4(), uuid4()
    queries = []

    class FakePool:
        async def fetchval(self, sql, *args):
            return 1  # member

        async def fetch(self, sql, *args):
            queries.append((sql, args))
            return [{"id": source_id, "project_id": project_id, "project_name": "ADNOC",
                     "title": "API 15S qualification", "venue": "API", "year": 2023,
                     "doi": "10.1/y", "category": "standards", "provider": "crossref",
                     "source_url": None, "origin": "crossref", "fulltext": "abstract_only",
                     "filename": None, "page_count": None, "created_at": None, "chunks": 3}]

    out = asyncio.run(knowledge_sources(project_id=project_id, user=uuid4(), pool=FakePool()))
    source = out["sources"][0]
    assert source["category"] == "standards" and source["url"] == "https://doi.org/10.1/y"
    assert source["project_id"] == str(project_id) and source["venue"] == "API"
    assert "project_members" in queries[0][0] and queries[0][1][1] == project_id
    # All: no project filter
    out = asyncio.run(knowledge_sources(project_id=None, user=uuid4(), pool=FakePool()))
    assert out["project_id"] is None and queries[-1][1][1] is None

    class NonMemberPool(FakePool):
        async def fetchval(self, sql, *args):
            return None

    try:
        asyncio.run(knowledge_sources(project_id=project_id, user=uuid4(),
                                      pool=NonMemberPool()))
        raise AssertionError("non-member must get 404")
    except HTTPException as exc:
        assert exc.status_code == 404


def test_overview_carries_targets_and_recommendation():
    from app.routes_monitoring import monitoring_overview

    class FakePool:
        async def fetch(self, sql, *args):
            if "GROUP BY s.project_id" in sql:
                return []
            if "FROM sources src" in sql:
                return [{"project_id": uuid4(), "category": "standards", "n": 3}]
            if "decision_gates" in sql:
                return []
            if "FROM projects p" in sql:
                return [{"id": uuid4(), "name": "ADNOC", "slug": "adnoc", "unread": 1,
                         "total": 2, "enabled": True, "interval_hours": 24,
                         "last_checked_at": None, "next_check_at": None,
                         "recommendation": "conditional_go"}]
            return []

    out = asyncio.run(monitoring_overview(user=uuid4(), pool=FakePool()))
    assert out["source_targets"]["standards"] == {"min": 8, "max": 15}
    assert out["projects"][0]["recommendation"]["value"] == "conditional_go"
    radar = next(iter(out["radar"].values()))
    assert radar["category_progress"]["standards"]["remaining_to_min"] == 5
