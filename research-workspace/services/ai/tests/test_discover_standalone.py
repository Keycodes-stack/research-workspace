"""POST /discover (wizard standalone search): fast, metadata-only, no ingest.

Regression tests for the ~2-minute wizard search (30 Nov 2026). The old route used
Mode A ``discover``, which resolves a PDF for every candidate it may return — one
Unpaywall call plus one Europe PMC DOI lookup per paper, in sequential batches.
The wizard only lists papers, and ingest-selected re-resolves the PDF itself, so
the search must do exactly one round of parallel metadata calls and nothing else.
"""
import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import numpy as np

from app.deps import get_embedder
from app.routes_discovery import router as discovery_router
from tests.fakes import hdr


class _KeepAllEmbedder:
    """Every candidate maximally similar: this file tests the metadata round and the
    usable filter; similarity filtering itself is covered in test_search_relevance."""

    dim = 2

    def embed_query(self, text):
        return np.array([1.0, 0.0], dtype=np.float32)

    def embed_documents(self, texts):
        return np.tile(np.array([1.0, 0.0], dtype=np.float32), (len(texts), 1))

OPENALEX = "https://api.openalex.org/works"
EUROPEPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"


def _work(doi, title, abstract_words, pdf=None, year=2024):
    inv = {}
    for i, w in enumerate(abstract_words):
        inv.setdefault(w, []).append(i)
    return {
        "doi": f"https://doi.org/{doi}",
        "title": title,
        "publication_year": year,
        "cited_by_count": 10,
        "authorships": [{"author": {"display_name": "A. Author"}}],
        "primary_location": {"source": {"display_name": "J. Test"}},
        "best_oa_location": {"pdf_url": pdf} if pdf else None,
        "abstract_inverted_index": inv or None,
    }


def _epmc(title, abstract, doi="10.1/e"):
    return {
        "title": title, "doi": doi, "authorString": "B. Author",
        "pubYear": "2024", "journalTitle": "J. Test", "abstractText": abstract,
        "fullTextUrlList": {"fullTextUrl": []},
    }


@pytest.fixture
def client(monkeypatch):
    """Minimal app with only the discovery router; every external call is mocked and counted."""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if str(request.url).startswith(OPENALEX):
            works = [
                _work("10.1/a", "Solid-state batteries for electric vehicles",
                      ["solid", "state", "batteries"], pdf="http://pdf.example/a.pdf"),
                _work("10.1/b", "Electric vehicle battery ageing", ["battery", "ageing"]),
                _work("10.1/c", "A title with no text", []),
            ]
            return httpx.Response(200, json={"results": works})
        if str(request.url).startswith(EUROPEPMC):
            return httpx.Response(200, json={"resultList": {"result": [
                _epmc("Solid-state battery safety", "safety of solid-state batteries")]}})
        raise AssertionError(f"unexpected external call: {request.url}")

    def fake_make_client(contact_email=""):
        return httpx.AsyncClient(transport=httpx.MockTransport(handler))

    monkeypatch.setattr("app.retrieval.pipeline.make_client", fake_make_client)
    app = FastAPI()
    app.include_router(discovery_router)
    app.dependency_overrides[get_embedder] = lambda: _KeepAllEmbedder()
    return TestClient(app, raise_server_exceptions=False), seen


def test_search_makes_one_metadata_round_only(client):
    api, seen = client
    r = api.post("/discover", json={"question": "solid state batteries electric vehicles", "top_n": 8},
                 headers=hdr())
    assert r.status_code == 200, r.text
    body = r.json()
    # One call per provider: no per-paper Unpaywall / DOI lookups, no ingest.
    assert len(seen) == 4, seen  # OpenAlex + Europe PMC + Semantic Scholar + Crossref, one round
    assert sum(u.startswith(OPENALEX) for u in seen) == 1
    assert sum(u.startswith(EUROPEPMC) for u in seen) == 1
    assert not any("unpaywall" in u or "DOI:" in u for u in seen)
    titles = {p["title"] for p in body["papers"]}
    assert titles == {
        "Solid-state batteries for electric vehicles",
        "Electric vehicle battery ageing",
        "Solid-state battery safety",
    }
    # The paper with neither a PDF link nor an abstract is dropped, as Mode A dropped it.
    assert {d["title"]: d["reason"] for d in body["dropped"]} == {
        "A title with no text": "no_text_available"}
    assert body["stats"]["returned"] == 3


def test_search_respects_top_n_and_term_filters(client):
    api, seen = client
    r = api.post("/discover", json={"question": "solid state batteries electric vehicles",
                                    "top_n": 1, "required_terms": ["ageing"]}, headers=hdr())
    assert r.status_code == 200, r.text
    assert [p["title"] for p in r.json()["papers"]] == ["Electric vehicle battery ageing"]
    assert len(seen) == 4, seen  # still a single round, even when filtering
    r = api.post("/discover", json={"question": "solid state batteries electric vehicles",
                                    "top_n": 8, "exclude_terms": ["safety"]}, headers=hdr())
    assert r.status_code == 200, r.text
    assert "Solid-state battery safety" not in {p["title"] for p in r.json()["papers"]}


def test_search_still_requires_a_user(client):
    api, _ = client
    r = api.post("/discover", json={"question": "solid state batteries electric vehicles"})
    assert r.status_code == 401
