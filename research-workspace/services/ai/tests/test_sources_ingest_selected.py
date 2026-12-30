"""POST /projects/{id}/sources/ingest-selected: real Postgres, fake S3, deterministic embedder.

PDF downloads are faked by monkeypatching the route module's make_client with an
httpx.MockTransport; abstract-only papers need no HTTP at all.
"""
from uuid import UUID

import httpx
import pytest

from tests.fakes import USER_A, USER_B, db_exec, hdr
from tests.helpers import make_pdf

from tests.test_sources_api import mk_project


def ingest(api, project, papers, user=USER_A):
    return api.post(f"/projects/{project}/sources/ingest-selected",
                    headers=hdr(user), json={"papers": papers})


def _pdf_client(monkeypatch, handler):
    monkeypatch.setattr(
        "app.routes_sources.make_client",
        lambda email: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


def test_ingest_selected_abstract_only_then_dedupes(api, db_url):
    p = mk_project(api)
    papers = [
        {"doi": "10.1/alpha", "title": "Alpha Study", "authors": ["A. One"],
         "abstract": "Alpha abstract text about batteries and storage.", "origin": "openalex"},
        {"title": "Beta Notes", "abstract": "Beta abstract text about grids and load."},
    ]
    r = ingest(api, p, papers)
    assert r.status_code == 200, r.text
    assert r.json()["skipped"] == []
    got = {s["title"]: s for s in r.json()["sources"]}
    assert got["Alpha Study"]["status"] == "ingested" and got["Alpha Study"]["doi"] == "10.1/alpha"
    assert got["Beta Notes"]["status"] == "ingested" and got["Beta Notes"]["doi"] is None

    async def check(pool):
        rows = await pool.fetch(
            "SELECT doi, title, fulltext::text AS ft FROM sources WHERE project_id=$1", UUID(p))
        assert {row["title"]: row["ft"] for row in rows} == {
            "Alpha Study": "abstract_only", "Beta Notes": "abstract_only"}
        assert await pool.fetchval(
            "SELECT count(*) FROM chunks c JOIN sources s ON s.id=c.source_id "
            "WHERE s.project_id=$1", UUID(p)) >= 2
    db_exec(db_url, check)

    # Same papers again: DOI in doi.org/upper-case form, title in other case/spacing, and a
    # repeat inside one request. All already_known, same ids, nothing re-ingested.
    r = ingest(api, p, [
        {"doi": "https://doi.org/10.1/ALPHA", "title": "Alpha Study",
         "abstract": "Alpha abstract text about batteries and storage."},
        {"title": "  beta   NOTES ", "abstract": "Beta abstract text about grids and load."},
        {"doi": "10.1/alpha", "title": "Alpha Study",
         "abstract": "Alpha abstract text about batteries and storage."},
    ])
    assert r.status_code == 200, r.text
    assert r.json()["skipped"] == []
    assert [s["status"] for s in r.json()["sources"]] == ["already_known"] * 3
    assert {s["source_id"] for s in r.json()["sources"]} == set(got[s]["source_id"] for s in got)

    async def counts(pool):
        assert await pool.fetchval(
            "SELECT count(*) FROM sources WHERE project_id=$1", UUID(p)) == 2
        assert await pool.fetchval(
            "SELECT count(*) FROM chunks c JOIN sources s ON s.id=c.source_id "
            "WHERE s.project_id=$1", UUID(p)) >= 2
    db_exec(db_url, counts)


def test_ingest_selected_pdf_fallback_and_failed_leaves_no_row(api, db_url, monkeypatch):
    p = mk_project(api)
    good_pdf = make_pdf([["Good paper text", "more content here about storage"]])

    def handler(request: httpx.Request):
        if request.url.path == "/good.pdf":
            return httpx.Response(200, content=good_pdf)
        if request.url.path == "/paywall.pdf":
            return httpx.Response(403)
        return httpx.Response(404)

    _pdf_client(monkeypatch, handler)
    r = ingest(api, p, [
        {"doi": "10.1/good", "title": "Good", "abstract": "good abs",
         "pdf_url": "https://x.test/good.pdf", "origin": "unpaywall"},
        {"doi": "10.1/pay", "title": "Paywalled", "abstract": "Paywalled abstract text.",
         "pdf_url": "https://x.test/paywall.pdf"},
        {"doi": "10.1/none", "title": "Nothing"},
    ])
    assert r.status_code == 200, r.text
    by = {s["title"]: s for s in r.json()["sources"]}
    assert by["Good"]["status"] == "ingested"
    assert by["Paywalled"]["status"] == "ingested"
    assert [s["title"] for s in r.json()["skipped"]] == ["Nothing"]
    assert "no text available" in r.json()["skipped"][0]["reason"]
    assert any(k[1].endswith(f"{by['Good']['source_id']}.pdf") for k in api.s3.objects)

    async def check(pool):
        rows = await pool.fetch(
            "SELECT title, fulltext::text AS ft FROM sources WHERE project_id=$1", UUID(p))
        assert {row["title"]: row["ft"] for row in rows} == {
            "Good": "full_text", "Paywalled": "abstract_only"}
    db_exec(db_url, check)


def test_ingest_selected_retries_a_failed_row(api, db_url, monkeypatch):
    p = mk_project(api)
    db_exec(db_url, lambda c: c.execute(
        "INSERT INTO sources (project_id, origin, doi, title, abstract, fulltext) "
        "VALUES ($1, 'openalex', '10.1/retry', 'Retry Paper', 'Retry abstract.', 'failed')",
        UUID(p)))
    _pdf_client(monkeypatch, lambda req: httpx.Response(
        200, content=make_pdf([["Retry paper text", "fresh content here"]])))

    r = ingest(api, p, [{"doi": "10.1/retry", "title": "Retry Paper",
                         "abstract": "Retry abstract.",
                         "pdf_url": "https://x.test/retry.pdf"}])
    assert r.status_code == 200, r.text
    assert r.json()["skipped"] == []
    assert r.json()["sources"][0]["status"] == "ingested"

    async def check(pool):
        rows = await pool.fetch(
            "SELECT fulltext::text AS ft FROM sources WHERE project_id=$1 AND doi='10.1/retry'",
            UUID(p))
        assert len(rows) == 1 and rows[0]["ft"] == "full_text"
    db_exec(db_url, check)


def test_ingest_selected_access_and_validation(api, db_url):
    p = mk_project(api)
    paper = [{"doi": "10.1/x", "title": "X", "abstract": "X abstract."}]

    assert ingest(api, p, paper, user=USER_B).status_code == 404
    db_exec(db_url, lambda c: c.execute(
        "INSERT INTO project_members (project_id, user_id, role) "
        "VALUES ($1, $2, 'viewer'::project_role)", UUID(p), UUID(USER_B)))
    assert ingest(api, p, paper, user=USER_B).status_code == 403

    assert ingest(api, p, []).status_code == 422
    assert ingest(api, p, [{"doi": "10.1/x"}]).status_code == 422
    assert ingest(api, p, [{"title": "X", "origin": "manual"}]).status_code == 422
    missing = "00000000-0000-0000-0000-000000000000"
    assert ingest(api, missing, paper).status_code == 404
