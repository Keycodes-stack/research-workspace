"""Search relevance: embedding-similarity rerank drops unrelated fields, never breaks search."""
import asyncio

import numpy as np

from app.relevance import normalize_title, rerank_by_similarity
from app.retrieval.models import Paper


class StubEmbedder:
    """Controlled cosines: query is [1, 0]; a document text containing 'sim=<x>' embeds
    to a unit vector with cosine x against the query. Anything else is orthogonal."""

    dim = 2

    def embed_query(self, text):
        return np.array([1.0, 0.0], dtype=np.float32)

    def embed_documents(self, texts):
        out = []
        for t in texts:
            sim = 0.0
            for tok in t.split():
                if tok.startswith("sim="):
                    sim = float(tok[4:].rstrip("."))
            out.append([sim, (1 - sim * sim) ** 0.5])
        return np.array(out, dtype=np.float32)


class BrokenEmbedder:
    dim = 2

    def embed_query(self, text):
        raise RuntimeError("embedder down")

    def embed_documents(self, texts):
        raise RuntimeError("embedder down")


def paper(title, sim, relevance=0.0, **kw):
    return Paper(title=title, abstract=f"sim={sim} abstract text", relevance=relevance, **kw)


def test_below_threshold_dropped_and_order_is_by_similarity():
    papers = [paper("junk", 0.45, relevance=1.0),          # API's top hit, unrelated
              paper("relevant b", 0.62, relevance=0.5),
              paper("relevant a", 0.69, relevance=0.4),
              paper("borderline junk", 0.48, relevance=0.9),
              Paper(title="no text", relevance=0.99)]      # unusable: never embedded/kept
    kept, applied = asyncio.run(rerank_by_similarity(StubEmbedder(), "waste heat", papers))
    assert applied
    assert [p.title for p in kept] == ["relevant a", "relevant b"]
    assert kept[0].relevance > kept[1].relevance >= 0.50   # relevance now carries similarity


def test_all_below_threshold_but_near_it_keeps_top_3_so_research_completes():
    papers = [paper(f"p{i}", sim) for i, sim in enumerate([0.30, 0.54, 0.51, 0.20, 0.52])]
    kept, applied = asyncio.run(rerank_by_similarity(StubEmbedder(), "q", papers))
    assert applied
    assert [p.title for p in kept] == ["p1", "p4", "p2"]    # closest three, similarity order


def test_all_far_below_threshold_keeps_none_junk_is_never_stored():
    # Live 14 Dec: search returned only unrelated papers and the keep-3 fallback stored them.
    papers = [paper(f"p{i}", sim) for i, sim in enumerate([0.30, 0.48, 0.44, 0.20, 0.46])]
    kept, applied = asyncio.run(rerank_by_similarity(StubEmbedder(), "q", papers))
    assert applied
    assert kept == []


def test_embedder_failure_falls_back_to_api_order_untouched():
    papers = [paper("first", 0.9, relevance=1.0), paper("second", 0.1, relevance=0.5)]
    kept, applied = asyncio.run(rerank_by_similarity(BrokenEmbedder(), "q", papers))
    assert not applied
    assert kept is papers
    assert [p.relevance for p in kept] == [1.0, 0.5]


def test_title_normalization_dedupes_case_and_whitespace_variants():
    from app.routes_tasks import top_by_api_relevance

    assert normalize_title("  Waste   Heat\nRecovery ") == "waste heat recovery"
    assert normalize_title(None) == ""
    known_titles = {normalize_title("Waste  Heat Recovery")}
    papers = [Paper(title="waste heat   recovery", abstract="x", relevance=1.0),
              Paper(title="A New Paper", abstract="x", relevance=0.5)]
    picked = top_by_api_relevance(papers, known_dois=set(), known_titles=known_titles)
    assert [p.title for p in picked] == ["A New Paper"]
