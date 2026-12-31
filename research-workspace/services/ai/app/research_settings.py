"""Per-project research settings (workstream A).

Stored in projects.research_settings (migration 025), never in projects.meta
(which holds the charter and insights only). A stored '{}' means all defaults.

Shape:
    evidence_scope: "uploads" | "api" | "both" (default "both") — which sources a
        research run or an /ask may use.
    repo_ids: string[] (default ["r1", "r2", "r3", "r4", "r5"]) — the active
        Knowledge Library entries. Those entries are frontend sample rows, not
        real repositories: there is no repository table and no backend provider
        per entry. Only the scholarly ids (r1, r2, r4, r7) gate the online
        search (OpenAlex + Europe PMC); the patent (r3), news (r6, r8) and
        drive (r5) ids have no backend provider and change nothing at run time.
    panel: "oss-gemini" | "gemini-qwen" — which model pair reasons. Mirrors the
        two available panels in apps/web/lib/v2/design/ai/models.ts; the other
        three panels there are marked unavailable (their providers have no key
        wired on this server) and are rejected here.
    reasoning: "balanced" | "deep" | "fast" (default "balanced") — stored and
        validated; no code consumes it yet, so it changes nothing at run time.
    providers: string[] (default the four search providers + public_web) — which
        providers the search pipeline may use: "openalex", "europepmc",
        "crossref", "semantic_scholar" search for papers; "public_web" fetches
        curated public manufacturer/standards/industry/commercial pages
        (public_web.py); "unpaywall" only
        resolves open-access PDFs for papers already found, so it never
        enables a search by itself. There is no Google Scholar provider:
        it has no official free API and scraping it is not done here.
    categories: string[] (default all five) — which source categories
        (academic / standards / industry / manufacturer / commercial) the
        search pipeline keeps. An empty list keeps none.
"""
import json
import logging
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, Field, field_validator

from .config import get_settings
from .orchestration.llm import LLM, LLMError, OpenAICompatLLM, PROVIDERS, build_llms

log = logging.getLogger(__name__)

EVIDENCE_SCOPES = ("uploads", "api", "both")
# The Knowledge Library's eight sample entries (apps/web/lib/v2/design/knowledge.ts).
REPO_IDS = ("r1", "r2", "r3", "r4", "r5", "r6", "r7", "r8")
# Only these stand for the scholarly search the backend actually runs.
SCHOLARLY_REPO_IDS = frozenset({"r1", "r2", "r4", "r7"})
# The store's active defaults: r1-r5 active, r6-r8 inactive in knowledge.ts.
DEFAULT_REPO_IDS = ["r1", "r2", "r3", "r4", "r5"]
PANEL_IDS = ("oss-gemini", "gemini-qwen")
REASONING_MODES = ("balanced", "deep", "fast")
# Academic providers the search pipeline can use. The first four search; unpaywall
# only resolves open-access PDFs. No Google Scholar: no official free API, no scraping.
SEARCH_PROVIDER_IDS = ("openalex", "europepmc", "crossref", "semantic_scholar")
PROVIDER_IDS = (*SEARCH_PROVIDER_IDS, "unpaywall", "public_web")
DEFAULT_PROVIDER_IDS = [*SEARCH_PROVIDER_IDS, "public_web"]
CATEGORY_IDS = ("academic", "standards", "industry", "manufacturer", "commercial")
DEFAULT_CATEGORY_IDS = list(CATEGORY_IDS)

# panel id -> ((provider_a, model_a), (provider_b, model_b)), mirroring the
# frontend MODEL_PANELS. Model A answers first; model B checks it.
PANELS: dict[str, tuple[tuple[str, str], tuple[str, str]]] = {
    "oss-gemini": (("groq", "openai/gpt-oss-120b"), ("gemini", "gemini-3.5-flash-lite")),
    "gemini-qwen": (("gemini", "gemini-3.8-flash"), ("groq", "qwen/qwen3.8-27b")),
}


def defaults() -> dict:
    """The settings a project with no stored value behaves as having."""
    return {"evidence_scope": "both", "repo_ids": list(DEFAULT_REPO_IDS),
            "panel": "oss-gemini", "reasoning": "balanced",
            "providers": list(DEFAULT_PROVIDER_IDS),
            "categories": list(DEFAULT_CATEGORY_IDS)}


class ResearchSettings(BaseModel):
    evidence_scope: Literal["uploads", "api", "both"] = "both"
    repo_ids: list[str] = Field(default_factory=lambda: list(DEFAULT_REPO_IDS))
    panel: Literal["oss-gemini", "gemini-qwen"] = "oss-gemini"
    reasoning: Literal["balanced", "deep", "fast"] = "balanced"
    providers: list[str] = Field(default_factory=lambda: list(DEFAULT_PROVIDER_IDS))
    categories: list[str] = Field(default_factory=lambda: list(DEFAULT_CATEGORY_IDS))

    @field_validator("repo_ids")
    @classmethod
    def _known_repos(cls, value: list[str]) -> list[str]:
        unknown = [r for r in value if r not in REPO_IDS]
        if unknown:
            raise ValueError(f"unknown repository id(s): {', '.join(unknown)}")
        return list(dict.fromkeys(value))  # de-duplicated, order kept

    @field_validator("providers")
    @classmethod
    def _known_providers(cls, value: list[str]) -> list[str]:
        unknown = [r for r in value if r not in PROVIDER_IDS]
        if unknown:
            raise ValueError(f"unknown provider id(s): {', '.join(unknown)}")
        return list(dict.fromkeys(value))

    @field_validator("categories")
    @classmethod
    def _known_categories(cls, value: list[str]) -> list[str]:
        unknown = [r for r in value if r not in CATEGORY_IDS]
        if unknown:
            raise ValueError(f"unknown category id(s): {', '.join(unknown)}")
        return list(dict.fromkeys(value))


def normalize_research_settings(raw) -> dict:
    """Stored settings with defaults filled in. A missing, unparseable or
    invalid stored value falls back to all defaults rather than failing a
    read; writes go through ResearchSettings and are rejected with 422."""
    if raw is None:
        return defaults()
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return defaults()
    if not isinstance(raw, dict):
        return defaults()
    try:
        return ResearchSettings(**raw).model_dump()
    except ValueError:
        return defaults()


def scholarly_search_enabled(settings: dict) -> bool:
    """True when the online search may run: at least one scholarly repository is
    active AND at least one search provider is selected. r3/r6/r8 have no
    backend provider and r5 is a drive entry, so none of them enables it;
    unpaywall alone does not either (it resolves PDFs, it does not search).
    Settings stored before providers existed have no key: all search providers."""
    if not (SCHOLARLY_REPO_IDS & set(settings.get("repo_ids") or [])):
        return False
    providers = settings.get("providers")
    if providers is None:
        return True
    return bool(set(SEARCH_PROVIDER_IDS) & set(providers))


async def project_research_settings(pool, project_id: UUID) -> dict:
    """A project's stored settings, normalised (defaults when nothing is stored)."""
    row = await pool.fetchval("SELECT research_settings FROM projects WHERE id=$1", project_id)
    return normalize_research_settings(row)


def _panel_llm(s, slot: str, provider: str, name: str) -> OpenAICompatLLM:
    """One panel model: same provider table as the global pair (llm.py PROVIDERS),
    but the provider and model name come from the panel, not from Settings."""
    if provider not in PROVIDERS:
        raise LLMError(f"unknown provider {provider!r}; use one of {sorted(PROVIDERS)}")
    url_attr, key_attr, key_var, _defaults = PROVIDERS[provider]
    key = getattr(s, key_attr) if key_attr else ""
    if key_attr and not key:
        raise LLMError(f"{key_var} is not set")
    if not getattr(s, url_attr):
        raise LLMError(f"{url_attr.upper()} is not set")
    return OpenAICompatLLM(
        name=f"model_{slot.lower()}:{provider}", base_url=getattr(s, url_attr), model=name, api_key=key,
        timeout=s.llm_timeout_s, max_tokens=s.llm_max_output_tokens or None, retries=5,
    )


def build_panel_llms(panel_id: str, settings=None) -> tuple[tuple[LLM, LLM], str | None]:
    """The model pair for a panel, plus the panel id actually used — None when it
    fell back to the global pair (unknown panel, or a panel model that cannot be
    built, e.g. its API key is missing). Raises LLMError only when the global
    pair cannot be built either."""
    s = settings or get_settings()
    panel = PANELS.get(panel_id)
    if panel is None:
        log.warning("unknown research panel %r; using the global model pair", panel_id)
        return build_llms(s), None
    try:
        (provider_a, name_a), (provider_b, name_b) = panel
        return (_panel_llm(s, "A", provider_a, name_a), _panel_llm(s, "B", provider_b, name_b)), panel_id
    except LLMError as exc:
        log.warning("research panel %r unavailable (%s); using the global model pair", panel_id, exc)
        return build_llms(s), None


async def load_project_llms(pool, project_id: UUID) -> tuple[tuple[LLM, LLM], str | None]:
    """(model pair, panel id actually used or None on fallback to the global pair)
    for a project, from its stored panel. Raises HTTPException 503, like
    get_llms, when no pair can be built at all."""
    settings = await project_research_settings(pool, project_id)
    try:
        return build_panel_llms(settings["panel"])
    except LLMError as exc:
        raise HTTPException(503, f"models not configured: {exc}") from exc
