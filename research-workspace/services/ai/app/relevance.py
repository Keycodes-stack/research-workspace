"""Embedding-similarity rerank for paper search results.

The literature APIs rank by keyword relevance against a short, generic query, so a
work-package search can return papers from unrelated fields (measured live: a waste-heat
project stored hypnosis, prostatitis and Russian-linguistics papers). Cosine similarity
between the search text and each candidate's title+abstract separates them cleanly with
the local BGE embedder: truly relevant papers measured 0.60-0.69, junk 0.44-0.48.

Every failure here falls back to the unfiltered API order: relevance filtering must
never be the reason a research run fails or returns nothing.
"""
import asyncio
import logging

import numpy as np

log = logging.getLogger(__name__)

SIMILARITY_THRESHOLD = 0.55   # measured junk <=0.48, relevant >=0.60; 0.50 let 3 junk titles through live (14 Dec)
KEEP_AT_LEAST = 3             # all below threshold but near it: keep the closest few
KEEP_FLOOR = 0.50             # below this the closest few are junk; keep none instead
QUERY_TIMEOUT_S = 600   # first call after a restart also loads the model on a 2-core CPU
DOCUMENTS_TIMEOUT_S = 600


def normalize_title(title: str | None) -> str:
    """One canonical form for title matching: case- and whitespace-insensitive, so the
    same paper is never stored twice under title variants ('Waste  Heat' == 'waste heat').
    A trailing ' / Author' segment (some APIs append it) is dropped for the same reason."""
    text = " ".join((title or "").split()).casefold()
    return text.split(" / ")[0].strip()


async def rerank_by_similarity(embedder, query_text: str, papers: list) -> tuple[list, bool]:
    """Filter+order usable papers by embedding similarity to the query.

    Returns (papers, applied). On any embedder failure returns the original list
    untouched with applied=False. Kept papers get p.relevance = similarity, so
    existing relevance-ordered picking yields similarity order.
    """
    usable = [p for p in papers if p.pdf_url or p.abstract]
    if not usable:
        return papers, False
    try:
        q = await asyncio.wait_for(
            asyncio.to_thread(embedder.embed_query, query_text), QUERY_TIMEOUT_S)
        texts = [f"{p.title}. {(p.abstract or '')[:500]}" for p in usable]
        vecs = await asyncio.wait_for(
            asyncio.to_thread(embedder.embed_documents, texts), DOCUMENTS_TIMEOUT_S)
        q = np.asarray(q, dtype=np.float64).ravel()
        v = np.asarray(vecs, dtype=np.float64)
        if v.ndim != 2 or v.shape[0] != len(usable) or v.shape[1] != q.shape[0]:
            raise ValueError(f"unexpected embedding shape {v.shape} for {len(usable)} papers")
        denom = np.linalg.norm(v, axis=1) * np.linalg.norm(q)
        sims = np.divide(v @ q, denom, out=np.zeros(len(usable)), where=denom > 0)
    except asyncio.CancelledError:
        raise
    except Exception:
        log.exception("similarity rerank failed; keeping the APIs' relevance order")
        return papers, False
    order = sorted(range(len(usable)), key=lambda i: -sims[i])   # stable: ties keep API order
    # Curated public-web pages (manufacturer/standards/industry/commercial) are
    # keyword-gated to the topic before fetching, so they are kept even when a
    # product page's wording scores under the paper threshold; their relevance
    # still records the measured similarity for ordering.
    kept = [i for i in order if sims[i] >= SIMILARITY_THRESHOLD
            or getattr(usable[i], "provider", None) == "public_web"]
    if not kept and sims[order[0]] >= KEEP_FLOOR:
        # Nothing clearly relevant, but the closest few are near the line: keep them so
        # research still completes. Below the floor they are junk (live 14 Dec: the same
        # 3 unrelated titles were stored by this fallback) — keep none; the run then
        # answers from sources the project already has.
        kept = order[:KEEP_AT_LEAST]
    for i in kept:
        usable[i].relevance = float(sims[i])
    return [usable[i] for i in kept], True
