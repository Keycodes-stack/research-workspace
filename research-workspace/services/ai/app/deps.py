"""Shared FastAPI dependencies (overridable in tests)."""
from functools import lru_cache
from uuid import UUID

from fastapi import Depends, HTTPException

from .clients import get_pool
from .config import get_settings
from .orchestration.llm import LLM, LLMError, build_llms
from .ingest.embeddings import BgeEmbedder, Embedder, HashEmbedder
from .ingest.service import IngestConfig
from .ingest.tokenizer import HFTokenizer, RegexTokenizer, Tokenizer


def _use_hash() -> bool:
    """Keyword hashing only when explicitly configured (EMBEDDER=hash). Falling back
    silently would turn semantic retrieval into keyword overlap without anyone noticing."""
    return get_settings().embedder == "hash"


@lru_cache
def _load_embedder() -> Embedder:
    return HashEmbedder() if _use_hash() else BgeEmbedder(get_settings().embedding_model)


@lru_cache
def _load_tokenizer() -> Tokenizer:
    return RegexTokenizer() if _use_hash() else HFTokenizer(get_settings().embedding_model)


def get_embedder() -> Embedder:
    try:
        return _load_embedder()
    except Exception as e:
        raise HTTPException(503, f"embedding model unavailable ({e.__class__.__name__}: {e}); "
                                 "install requirements-ml.txt or set EMBEDDER=hash for development")


def get_tokenizer() -> Tokenizer:
    try:
        return _load_tokenizer()
    except Exception as e:
        raise HTTPException(503, f"tokenizer unavailable ({e.__class__.__name__}: {e}); "
                                 "install requirements-ml.txt or set EMBEDDER=hash for development")


def get_llms() -> tuple[LLM, LLM]:
    try:
        return build_llms(get_settings())
    except LLMError as e:
        raise HTTPException(503, f"models not configured: {e}")


async def get_project_llms(thread_id: UUID | None = None, task_id: UUID | None = None,
                           pool=Depends(get_pool)) -> tuple[LLM, LLM]:
    """Model pair for the project behind an /ask thread (thread_id) or a canvas
    task (task_id), from that project's stored research panel — see
    research_settings.load_project_llms. The panel falls back to the global pair
    when it cannot be built. A thread/task that does not exist yet resolves to
    no project, so the global pair is returned and the handler 404s as before."""
    from .research_settings import load_project_llms

    project_id = None
    if thread_id is not None:
        project_id = await pool.fetchval(
            "SELECT t.project_id FROM threads th JOIN tasks t ON t.id = th.task_id WHERE th.id=$1", thread_id)
    elif task_id is not None:
        project_id = await pool.fetchval("SELECT project_id FROM tasks WHERE id=$1", task_id)
    if project_id is None:
        return get_llms()
    llms, _panel = await load_project_llms(pool, project_id)
    return llms


def make_ingest_config(embedder: Embedder, tokenizer: Tokenizer) -> IngestConfig:
    s = get_settings()
    return IngestConfig(
        embedder=embedder, tokenizer=tokenizer,
        chunk_tokens=s.chunk_tokens, chunk_overlap=s.chunk_overlap,
        expected_dim=s.embedding_dim,
    )
