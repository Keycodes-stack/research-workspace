import asyncio

from app.categories import classify_source
from app.finding_fields import extract_finding_fields
from app.monitoring import affected_findings, assess_signal, decide, parse_assessment
from app.queries import deterministic_queries, deterministic_queries_with_angles, generate_queries
from app.retrieval import crossref, semanticscholar
from app.retrieval.models import Paper
from app.retrieval.pipeline import merge_papers


def test_categories():
    assert classify_source("API RP 15S qualification of spoolable pipe") == "standards"
    assert classify_source("ISO 14692 GRP piping design") == "standards"
    assert classify_source("RTP product datasheet", url="https://example.com/x.pdf") == "manufacturer"
    assert classify_source("Lifecycle cost comparison of composite pipe") == "commercial"
    assert classify_source("Field trial case study of GRE flowlines") == "industry"
    assert classify_source("Permeation in thermoplastic composite pipes", venue="Composites Part B") == "academic"
    assert classify_source("Anything", url="https://www.dnv.com/rules") == "standards"


def test_deterministic_queries_cover_facets():
    qs = deterministic_queries("non-metallic composite pipes carbon steel corrosive flowlines UAE")
    assert 2 <= len(qs) <= 6
    assert len(set(qs)) == len(qs)
    assert any("standards" in q for q in qs)


def test_generate_queries_model_and_fallback():
    class GoodLLM:
        async def complete(self, system, user):
            return '["composite pipe H2S resistance", "RTP qualification API 15S", "UAE composite pipe manufacturing"]'

    class BadLLM:
        async def complete(self, system, user):
            raise RuntimeError("down")

    qs = asyncio.run(generate_queries("composite pipes flowlines", llm=GoodLLM()))
    assert any("H2S" in q for q in qs)
    qs2 = asyncio.run(generate_queries("composite pipes flowlines", llm=BadLLM()))
    assert qs2 == deterministic_queries("composite pipes flowlines")


def test_provider_parsers():
    p = semanticscholar.parse_paper({
        "title": "TCP study", "abstract": "abs", "year": 2024, "venue": "JCP",
        "citationCount": 5, "authors": [{"name": "A B"}],
        "externalIds": {"DOI": "10.1000/XYZ"}, "openAccessPdf": {"url": "https://x/y.pdf"}})
    assert p.doi == "10.1000/xyz" and p.provider == "semantic_scholar" and p.pdf_url
    c = crossref.parse_work({
        "title": ["GRE pipes"], "DOI": "10.2000/abc", "author": [{"given": "C", "family": "D"}],
        "container-title": ["Polymers"], "issued": {"date-parts": [[2023, 5]]},
        "is-referenced-by-count": 9, "abstract": "<jats:p>Hello <jats:italic>world</jats:italic></jats:p>"})
    assert c.year == 2023 and c.abstract == "Hello world" and c.provider == "crossref"


def test_merge_dedupes_across_providers():
    a = Paper(title="Same Paper", doi="10.1/x", relevance=0.5)
    b = Paper(title="Same paper", doi="10.1/x", relevance=0.9, abstract="abs")
    merged = merge_papers([a], [b])
    assert len(merged) == 1 and merged[0].abstract == "abs"


def test_finding_fields_extract_only_what_is_there():
    f = extract_finding_fields(
        "RTP pipe operated at 100 bar in sour service with H2S exposure.",
        "The RTP line operated at 100 bar. However, long-term degradation remains uncertain.",
        confirmed=True, found_by=["model_a", "model_b"])
    assert "RTP" in f["technology"]
    assert "100 bar" in f["operating_conditions"]
    assert "degradation" in f["limitations"]
    assert f["confidence"] == "high"
    empty = extract_finding_fields("Something general.", "", confirmed=False, found_by=["model_a"])
    assert empty["technology"] is None and empty["confidence"] == "low"


def test_affected_findings_and_decide():
    items = [{"id": "1", "claim_text": "Composite pipes resist corrosion in flowline service"},
             {"id": "2", "claim_text": "Solar thermal heating for factories"}]
    hit = affected_findings("Composite pipe corrosion flowline study", "corrosion resistance", items)
    assert hit == ["1"]
    rec, risks = decide([], 0)
    assert rec == "no_go" and risks
    many = [{"status": "verified", "confirmed": True}] * 6
    rec, risks = decide(many, 0)
    assert rec == "conditional_go"  # never plain Go without internal data/lab validation
    assert any("lab" in r["detail"] for r in risks)


def test_monitoring_overview_is_member_scoped():
    from uuid import uuid4
    from app.routes_monitoring import monitoring_overview

    queries = []

    class FakePool:
        async def fetch(self, sql, *args):
            queries.append(sql)
            if "GROUP BY s.project_id" in sql:
                return []
            if "FROM sources src" in sql or "decision_gates" in sql:
                return []
            if "FROM projects p" in sql:
                return [{"id": uuid4(), "name": "ADNOC", "slug": "adnoc", "unread": 2, "total": 3,
                         "enabled": True, "interval_hours": 24,
                         "last_checked_at": None, "next_check_at": None}]
            return [{"id": uuid4(), "project_id": uuid4(), "project_name": "ADNOC",
                     "project_slug": "adnoc", "title": "New paper", "status": "unread",
                     "category": "academic", "affected_item_ids": [], "created_at": None}]

    out = asyncio.run(monitoring_overview(user=uuid4(), pool=FakePool()))
    assert out["counts"] == {"unread": 2, "total": 3, "projects": 1}
    assert out["signals"][0]["project_name"] == "ADNOC"
    assert all("project_members" in q for q in queries)


def test_angles_cover_facets():
    angled = deterministic_queries_with_angles("composite pipes corrosive flowlines UAE")
    labels = [a for a, _q in angled]
    assert labels[0] == "core"
    assert "standards" in labels and "manufacturing" in labels
    assert len({q for _a, q in angled}) == len(angled)


def test_parse_assessment_clamps_and_rejects():
    ok = parse_assessment('noise {"summary":"New RTP field data","impact":"Supports conditional go",'
                          '"severity":"HIGH","relevance":"direct","confidence":"medium"} tail')
    assert ok["severity"] == "high" and ok["relevance"] == "direct"
    weird = parse_assessment('{"summary":"x","severity":"critical","relevance":"huge","confidence":"sure"}')
    assert weird["severity"] == "medium" and weird["relevance"] == "indirect"
    assert parse_assessment("no json here") is None
    assert parse_assessment('{"impact":"no summary"}') is None


def test_assess_signal_fallback_and_failure():
    paper = Paper(title="GRE flowline field trial", abstract="Two years sour service, no failures.")

    class Good:
        name = "model_a:compat"
        async def complete(self, system, user):
            return '{"summary":"Field trial supports GRE","impact":"","severity":"medium","relevance":"direct","confidence":"high"}'

    class Bad:
        name = "model_b:gemini"
        async def complete(self, system, user):
            raise RuntimeError("down")

    out = asyncio.run(assess_signal([Bad(), Good()], "ADNOC", "composite vs steel", paper, ["claim"]))
    assert out["model"] == "model_a:compat" and out["relevance"] == "direct"
    assert asyncio.run(assess_signal([Bad()], "ADNOC", "", paper, [])) is None
    assert asyncio.run(assess_signal(None, "ADNOC", "", paper, [])) is None
