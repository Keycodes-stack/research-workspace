"""Evidence library: every research work package is researched by the AI engine, automatically.

Flow per work package: the top papers by API relevance are stored (open discovery; closed repositories use only their
locked sources) -> the best passages go to both models -> the verified claims become evidence items. Model A is the
judge, as in /ask. The result is shown on the project's Evidence page and its references are added to the work
package document."""
import asyncio
import json
import logging
from datetime import date, datetime, timezone
from functools import partial
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.encoders import jsonable_encoder

from .access import task_for_user, project_for_user, task_sources
from .auth import require_user
from .clients import get_pool, get_s3
from .config import get_settings
from .deps import get_embedder, get_tokenizer
from .research_settings import load_project_llms, normalize_research_settings, scholarly_search_enabled
from .governance import Meter, check_budget, audit
from .ingest import store
from .measurements import measurements_for
from .orchestration.engine import CrossCheckFailed, run_dual
from .orchestration.prompts import fit_to_budget
from .orchestration.schema import ContextChunk
from .routes_tasks import (
    MAX_PASSAGES_PER_SOURCE, _cross_check_note, progress, reading_order, search_and_store, stage_message,
)
from .verification.verifier import VerifyConfig
from .word_export import validate_rich_document, validate_sfdt
from .finding_fields import extract_finding_fields
from .queries import generate_queries, preferred_categories, wp_angles

log = logging.getLogger(__name__)
router = APIRouter(tags=["evidence"])

REFERENCES_HEADING = "Evidence references"
_PROVIDER_NAMES = {"mistral": "Mistral", "groq": "Groq", "gemini": "Gemini", "ollama": "Ollama", "compat": "Compat"}
_background: dict[UUID, asyncio.Task] = {}  # live run jobs by work-package task: strong references, so running
# tasks are not garbage-collected, and the cancel endpoint can find the job for a task. Entries are removed
# by the done callback when the job finishes (see _forget_job).
_slots: asyncio.Semaphore | None = None    # at most two work packages researched at once (provider rate limits)


def _forget_job(task_id: UUID, job: asyncio.Task) -> None:
    """Drop a finished run from the live-run registry — only if it is still the registered job, so a
    re-run queued after it can never be forgotten by the earlier job's callback."""
    if _background.get(task_id) is job:
        del _background[task_id]


def _limit() -> asyncio.Semaphore:
    global _slots
    if _slots is None:
        _slots = asyncio.Semaphore(2)
    return _slots


# ---- what the research asks -----------------------------------------------------------------------------------

def model_label(provider: str, name: str) -> str:
    """The name shown on evidence tags, from the configured provider and model (e.g. 'Mistral mistral-small-latest')."""
    base = _PROVIDER_NAMES.get(provider, provider.title() if provider else "Model")
    return f"{base} {name}".strip() if name else base


def configured_models() -> dict[str, dict[str, str]]:
    s = get_settings()
    return {"model_a": {"label": model_label(s.model_a_provider, s.model_a_name)},
            "model_b": {"label": model_label(s.model_b_provider, s.model_b_name)}}


def panel_model_labels(panel_id: str | None) -> dict[str, dict[str, str]]:
    """The evidence-run model labels for a research panel — the models that panel actually uses.
    None means the run fell back to the global pair, so the global labels are shown instead."""
    if panel_id is None:
        return configured_models()
    from .research_settings import PANELS

    (provider_a, name_a), (provider_b, name_b) = PANELS[panel_id]
    return {"model_a": {"label": model_label(provider_a, name_a)},
            "model_b": {"label": model_label(provider_b, name_b)}}


def _items(value: Any) -> list[str]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return [value] if value.strip() else []
    return [str(x).strip() for x in value or [] if str(x).strip()]


def build_question(project: dict, wp: dict) -> str:
    """The research question, composed from the project's and the work package's own fields."""
    parts = [
        ("Project", project.get("name")),
        ("Objective", project.get("business_objective")),
        ("Background", project.get("business_case")),
        ("Expected outcome", project.get("expected_outcome")),
        ("In scope", "; ".join(_items(project.get("in_scope")))),
        ("Out of scope", "; ".join(_items(project.get("out_of_scope")))),
        ("Work package", wp.get("title")),
        ("Brief", wp.get("brief")),
        ("Stage", wp.get("stage")),
        ("Due", str(wp["due_date"]) if wp.get("due_date") else None),
    ]
    return "\n".join(f"{k}: {str(v).strip()}" for k, v in parts if v and str(v).strip())


def search_text(project: dict, wp: dict) -> str:
    """Short text for the paper search: the project objective first, then the work package
    title. Objective-first matters: generic WP titles ('Commercial case and payback
    sensitivity') otherwise dilute the topic and unrelated papers pass the relevance
    filter (live 14 Dec, DiVA demo)."""
    text = " ".join(x for x in (project.get("business_objective") or project.get("name"), wp.get("title")) if x)
    return " ".join(text.split())[:300]


# ---- scheduling -----------------------------------------------------------------------------------------------

async def schedule_runs(pool, project_id: UUID, task_ids: list[UUID], requested_by: UUID | None,
                        prior_context: str | None = None) -> list[UUID]:
    """Mark the work packages as queued and start each research run in the background. A run already in progress
    is left alone (so prior_context cannot be injected into a run someone already started by hand).
    prior_context is findings from earlier work packages in a pipeline run; a single-package run
    passes None and behaves exactly as before."""
    queued = []
    for tid in task_ids:
        row = await pool.fetchrow(
            """INSERT INTO evidence_runs (task_id, project_id, status, requested_by, started_at, finished_at, error)
               VALUES ($1, $2, 'queued', $3, now(), NULL, NULL)
               ON CONFLICT (task_id) DO UPDATE
                 SET status = 'queued', requested_by = EXCLUDED.requested_by, started_at = now(),
                     finished_at = NULL, error = NULL, references_added = false
                 WHERE evidence_runs.status NOT IN ('queued', 'running')
               RETURNING task_id""",
            tid, project_id, requested_by)
        if row is None:
            continue
        queued.append(tid)
        job = asyncio.create_task(_run_guarded(tid, requested_by, prior_context))
        _background[tid] = job
        job.add_done_callback(partial(_forget_job, tid))
    return queued


async def schedule_project_runs(pool, project_id: UUID, requested_by: UUID | None) -> list[UUID]:
    """Called when a project is created: one run for every work package it was created with."""
    rows = await pool.fetch("SELECT id FROM tasks WHERE project_id=$1 AND work_package_id IS NOT NULL", project_id)
    return await schedule_runs(pool, project_id, [r["id"] for r in rows], requested_by)


async def sweep_stale(pool) -> None:
    """At start-up: every run still marked queued or running is failed. Its background job lived in the previous
    process, so no run can still be going, and none stays stuck (which would block 'Start research' with 409)."""
    await pool.execute(
        """UPDATE evidence_runs SET status='failed', error='The research was interrupted. Run it again.',
                  finished_at=now()
           WHERE status IN ('queued', 'running')""")


RETRY_PAUSES_S = (60, 180, 300, 600)  # models busy: wait, then try again — 5 attempts in all, pauses
# totalling 19 minutes, still well inside the 7200s run cap. Completion beats speed: a busy provider
# must not fail the research.
# One run gets at most this long in total, retries and their pauses included. Completion beats speed:
# the cap is a last-resort bound for a truly dead run (a hung download, a stuck embedding, the models
# never answering), set far above any healthy run so a slow run still finishes. Past it the run is
# marked failed, never left 'running'.
RUN_TIMEOUT_S = 7200
RUN_TIMEOUT_ERROR = "The research timed out. Run it again."
RUN_CANCELLED_ERROR = "The research was cancelled."


async def _run_with_retries(task_id: UUID, requested_by: UUID | None, pool,
                            prior_context: str | None = None) -> None:
    """Run the research, retrying automatically when the models are busy. Only after every attempt fails is the work
    package marked failed, with a plain reason."""
    last: Exception | None = None
    for attempt in range(len(RETRY_PAUSES_S) + 1):
        try:
            async with _limit():                       # the slot is held only while a run is actually working
                await run_evidence(task_id, requested_by, prior_context)
            return
        except CrossCheckFailed as exc:
            last = exc
            log.warning("evidence run for task %s: models busy (attempt %d): %s", task_id, attempt + 1, str(exc)[:200])
        except Exception as exc:
            log.exception("evidence run failed for task %s", task_id)
            # A bare timeout (or any exception with no message) must never reach the chat as a raw
            # class name like "TimeoutError": the user sees a plain reason instead.
            if isinstance(exc, asyncio.TimeoutError):
                message = RUN_TIMEOUT_ERROR
            else:
                message = str(exc)[:500] or "The research could not finish. Run it again."
            await _finish(pool, task_id, "failed", error=message)
            return
        if attempt < len(RETRY_PAUSES_S):
            progress(task_id, stage_message(
                6, f"the models are busy; trying again in {RETRY_PAUSES_S[attempt]} seconds..."))
            await asyncio.sleep(RETRY_PAUSES_S[attempt])
    reason = _cross_check_note(str(last)) if last else "The research did not finish."
    await _finish(pool, task_id, "failed", error=f"{reason} It was tried {len(RETRY_PAUSES_S) + 1} times. "
                                                  "Press Retry to start it again.")


async def _run_guarded(task_id: UUID, requested_by: UUID | None,
                       prior_context: str | None = None) -> None:
    """Run the research inside one overall deadline (RUN_TIMEOUT_S, retries and their pauses included). A run that
    stalls past it is marked failed with a plain reason, so a row is never left stuck in 'running' — the
    start-up sweep covers runs interrupted by a restart instead. The semaphore slot is released by the
    `async with _limit()` even when the timeout (or a cancel) unwinds the run mid-attempt. An outer
    cancellation is not caught here: it must keep propagating, and the cancel endpoint marks the row."""
    pool = await get_pool()
    try:
        await asyncio.wait_for(_run_with_retries(task_id, requested_by, pool, prior_context), RUN_TIMEOUT_S)
    except asyncio.TimeoutError:
        log.warning("evidence run for task %s timed out after %ss", task_id, RUN_TIMEOUT_S)
        await _finish(pool, task_id, "failed", error=RUN_TIMEOUT_ERROR)


async def _cancel_live_run(task_id: UUID, pool) -> dict:
    """Cancel the live research job for one work package and mark its run failed with a plain reason, so the
    chat shows the error with Retry. The thread and its history are untouched: only the evidence_runs row
    changes. A run that already finished (or never started) is a 409, not a cancel."""
    job = _background.get(task_id)
    if job is None or job.done():
        row = await pool.fetchrow("SELECT status FROM evidence_runs WHERE task_id=$1", task_id)
        if row is not None and row["status"] in ("complete", "failed", "waiting"):
            raise HTTPException(409, "This research has already finished.")
        raise HTTPException(409, "This work package is not being researched right now.")
    job.cancel()
    # The cancelled guard never finishes the row itself (CancelledError is not an Exception its retry loop
    # catches), so the row is marked here. The guard may already have been inside _finish when the cancel
    # landed; both write 'failed', so the row ends failed either way.
    await _finish(pool, task_id, "failed", error=RUN_CANCELLED_ERROR)
    return {"task_id": str(task_id), "status": "failed"}


# Stage auto-advance (PROVISIONAL — needs the manager to confirm it): when an evidence run completes, the work
# package moves one stage forward. "Decided" is never reached this way — a decision is not a research outcome —
# so "Business Case" and "Decided" have no entry here and stay put, as does any unknown stage value. To change
# the rule, edit this one mapping only.
STAGE_AUTO_ADVANCE = {"Discovery": "Validation", "Validation": "Business Case"}


async def _advance_stage(pool, task_id: UUID) -> None:
    """Move the work package one stage forward per STAGE_AUTO_ADVANCE. A stage with no entry in the mapping
    ("Business Case", "Decided", or anything unknown) is left unchanged."""
    row = await pool.fetchrow(
        """SELECT w.stage FROM tasks t LEFT JOIN work_packages w ON w.id = t.work_package_id WHERE t.id=$1""",
        task_id)
    if row is None:
        return
    nxt = STAGE_AUTO_ADVANCE.get(row["stage"])
    if nxt is None:
        return
    await pool.execute(
        """UPDATE work_packages SET stage=$2 WHERE id=(SELECT work_package_id FROM tasks WHERE id=$1)
           AND stage=$3""",
        task_id, nxt, row["stage"])


def dual_values(result) -> dict[str, str | None]:
    """The four dual-result values a run stores, as JSON text ready for the JSONB columns (UUIDs become
    strings). A value is NULL when the run produced no such value: an empty record (no model ran), and the
    disagreement on a run the models agreed on. Only the run's own DualResult goes in — never a re-run."""
    if result is None:
        return {"model_a": None, "model_b": None, "judge": None, "disagreement": None}
    enc = jsonable_encoder({"model_a": result.model_a, "model_b": result.model_b,
                            "judge": result.judge, "disagreement": result.disagreement})
    return {k: (json.dumps(v) if v else None) for k, v in enc.items()}


def _jsonb(value):
    """A JSONB column as read by asyncpg: a dict already, or JSON text."""
    if value is None:
        return None
    return json.loads(value) if isinstance(value, str) else value


def _dual_breakdown(model_a, model_b) -> dict[str, dict[str, Any]]:
    """Per-model breakdown from the stored run_dual records — the same shape the Ask endpoint returns
    (routes_tasks._model_breakdown), rebuilt from what the run persisted. The records hold only the claims
    that survived verification, so purged claims appear as a count only: verify_answer drops them before
    the record is built, and only the purge reason survives (in the record's issues strings, e.g.
    "claim 2 purged: quote_not_found"). Every listed claim is verified, so its reason is "ok" — the reason
    verify_answer records for every verified claim."""
    out: dict[str, dict[str, Any]] = {}
    for key, rec in (("model_a", model_a), ("model_b", model_b)):
        if not rec:
            continue
        claims = rec.get("claims") or []
        out[key] = {
            "verified": sum(1 for c in claims if c.get("verified")),
            "purged": rec.get("purged", 0),
            "status": rec.get("status"),
            "notes": rec.get("notes"),
            "claims": [{"text": c.get("text", ""), "quote": c.get("quote", ""),
                        "verified": bool(c.get("verified")), "reason": "ok",
                        "match_kind": c.get("match_kind"),
                        "chunk_ids": [str(x) for x in c.get("chunk_ids") or []]} for c in claims],
        }
    return out


def _dual_chunk_ids(model_a, model_b, disagreement) -> list[str]:
    """Every chunk id the stored drafts cite, in first-seen order: the models' claims, the disagreement's
    own claims and conflict positions."""
    seen: list[str] = []

    def add(ids):
        for cid in ids or []:
            s = str(cid)
            if s not in seen:
                seen.append(s)

    for rec in (model_a, model_b):
        for c in (rec or {}).get("claims") or []:
            add(c.get("chunk_ids"))
    d = disagreement or {}
    for c in (*d.get("model_a_claims", []), *d.get("model_b_claims", [])):
        add(c.get("chunk_ids"))
    for conflict in d.get("conflicts", []):
        for pos in (conflict.get("position_a"), conflict.get("position_b")):
            if pos:
                add(pos.get("chunk_ids"))
    return seen


def _chunk_meta_from_rows(rows) -> dict[str, dict[str, Any]]:
    """Source label, pages and passage text for each chunk — the same shape as the Ask endpoint's chunks map."""
    return {
        str(cid): {
            "label": (r["title"] or r["filename"] or "untitled") + (f", doi:{r['doi']}" if r["doi"] else ""),
            "source_id": str(r["source_id"]), "filename": r["filename"], "doi": r["doi"], "origin": str(r["origin"]),
            "url": f"https://doi.org/{r['doi']}" if r["doi"] else r["source_url"], "in_library": r["in_library"],
            "page_start": r["page_start"], "page_end": r["page_end"],
            "sha256": r["sha256"], "text": r["text"],
        } for cid, r in rows.items()
    }


async def _finish(pool, task_id: UUID, status: str, *, statement: str | None = None, papers_read: int = 0,
                  models: dict | None = None, error: str | None = None, dual=None) -> None:
    """Mark a run finished. `dual` is the DualResult of a run whose models were asked: its four stored values
    go with it. Every other _finish call — early exits, waiting, failed — writes NULL for all four, so a re-run
    never shows the previous run's drafts."""
    values = dual_values(dual)
    await pool.execute(
        """UPDATE evidence_runs SET status=$2, statement=$3, papers_read=$4, models=$5::jsonb, error=$6,
                  model_a=$7::jsonb, model_b=$8::jsonb, judge=$9::jsonb, disagreement=$10::jsonb,
                  finished_at=now()
           WHERE task_id=$1""",
        task_id, status, statement, papers_read, json.dumps(models or {}), error,
        values["model_a"], values["model_b"], values["judge"], values["disagreement"])
    if status == "complete":
        await _advance_stage(pool, task_id)
        # The stored progress is hand-kept (default 0), but the list derivation already counts a
        # finished run as 100 — so persist 100 here, and list_tasks / the Word export agree too.
        # tasks.status is untouched: the approval lock (PUT /tasks/{id}/sources, approve) keys off
        # tasks.status = 'draft', not this column. No-op for a task with no work package row.
        await pool.execute(
            """UPDATE work_packages SET progress=100
               WHERE id=(SELECT work_package_id FROM tasks WHERE id=$1)""",
            task_id)


# ---- the research itself --------------------------------------------------------------------------------------

async def _research_row(pool, task_id: UUID):
    """The project and work package fields the research question is built from. The brief lives on the task."""
    return await pool.fetchrow(
        """SELECT t.id AS task_id, t.project_id, p.mode::text AS mode, p.name, p.business_objective,
                  p.business_case, p.expected_outcome, p.in_scope, p.out_of_scope, p.research_settings,
                  w.title, t.brief, w.stage, w.due_date
           FROM tasks t JOIN projects p ON p.id = t.project_id
           LEFT JOIN work_packages w ON w.id = t.work_package_id
           WHERE t.id = $1""", task_id)


async def _existing_source_ids(pool, project_id: UUID, source_ids: list) -> list:
    """Fallback when the online search fails: every project source that already holds text, plus
    whatever the run had already selected (uploads), deduplicated in order. The models then answer
    from existing evidence instead of the run failing on a search outage."""
    rows = await pool.fetch(
        """SELECT s.id FROM sources s WHERE s.project_id = $1
           AND EXISTS (SELECT 1 FROM chunks c WHERE c.source_id = s.id)""",
        project_id)
    return list(dict.fromkeys([*source_ids, *[r["id"] for r in rows]]))


async def run_evidence(task_id: UUID, requested_by: UUID | None,
                       prior_context: str | None = None) -> None:
    pool = await get_pool()
    cfg = get_settings()
    row = await _research_row(pool, task_id)
    if row is None:
        return
    project_id = row["project_id"]
    project, wp = dict(row), dict(row)
    question = build_question(project, wp)
    if prior_context and prior_context.strip():
        # Sequential pipeline: this package builds on what the earlier packages found.
        question += ("\nPrior work package findings (from earlier packages in this pipeline; "
                     "build on them, do not repeat them):\n" + prior_context.strip()[:3000])
    await pool.execute("UPDATE evidence_runs SET status='running', question=$2 WHERE task_id=$1", task_id, question)
    progress(task_id, stage_message(1, f"{wp.get('title') or 'work package'} — {search_text(project, wp)[:160]}"),
             reset=True)
    # The project's stored research settings (defaults when nothing is stored). The run's model labels come
    # from its panel; if the panel pair cannot be built and the global pair is used instead, the labels are
    # corrected to the global pair at step 3 below.
    settings = normalize_research_settings(row["research_settings"])
    scope = settings["evidence_scope"]
    run_models = panel_model_labels(settings["panel"])

    # 1. Sources: closed repositories use their locked sources only; open discovery follows the project's stored
    #    evidence scope — "uploads" never searches online, "api" never reads the uploads, "both" does both.
    #    The online search runs only when a scholarly repository is active in the project's settings: the
    #    Knowledge Library entries are sample rows, not real repositories, and only the scholarly ones (r1, r2,
    #    r4, r7) stand for the OpenAlex / Europe PMC search this backend actually runs. The patent (r3), news
    #    (r6, r8) and drive (r5) entries have no backend provider and change nothing here.
    online = False
    if row["mode"] == "closed_repository":
        source_ids = [s["id"] for s in await task_sources(pool, task_id)]
        if not source_ids:
            await _finish(pool, task_id, "waiting", statement="Waiting for sources: approve the work package's sources.")
            return
        uploads = []
    else:
        uploads = [r["id"] for r in await pool.fetch(
            "SELECT id FROM sources WHERE project_id=$1 AND origin = 'user_upload'", project_id)] \
            if scope != "api" else []
        source_ids = uploads
        online = scope != "uploads" and scholarly_search_enabled(settings)
        if scope == "api" and not online:
            # The scope needs the online search, but no scholarly repository is active: nothing can be searched
            # and there are no uploads to fall back on, so the run waits instead of answering from nothing.
            await _finish(pool, task_id, "waiting",
                          statement="Online search is off for this project: no scholarly repository is active in "
                                    "its research settings, so no papers can be searched. Turn on a scholarly "
                                    "repository, or change the evidence scope to uploads.")
            return

    embedder, tokenizer, s3 = get_embedder(), get_tokenizer(), get_s3()
    if row["mode"] != "closed_repository" and online:
        try:
            run_llms, _panel = await load_project_llms(pool, project_id)
            # The work package's own angles focus its search (a commercial package searches cost,
            # a risk package standards/risks); the queries are stored on the run as before.
            angles = wp_angles(wp.get("title"))
            progress(task_id, stage_message(2, f"angles: {', '.join(angles)}"))
            queries = await generate_queries(search_text(project, wp),
                                             llm=run_llms[0] if run_llms else None, angles=angles,
                                             context=prior_context)
            await pool.execute("UPDATE evidence_runs SET queries=$2::jsonb WHERE task_id=$1",
                               task_id, json.dumps(queries))
            results, _picked, _found, _stats = await search_and_store(
                pool, s3, embedder, tokenizer, cfg, project_id, task_id, search_text(project, wp),
                reuse_known=True, queries=queries,
                preferred_categories=preferred_categories(angles),
                providers=settings.get("providers"), categories=settings.get("categories"))
        except asyncio.CancelledError:
            raise
        except Exception:
            # A search outage must not fail the research: continue with the evidence the project
            # already holds. Only a project with no stored text at all reaches the no-passage
            # complete path below.
            log.exception("online search failed for task %s; continuing with existing sources", task_id)
            progress(task_id, stage_message(
                4, "online search failed; continuing with the papers already in this project..."))
            try:
                source_ids = await _existing_source_ids(pool, project_id, source_ids)
            except Exception:
                log.exception("could not load existing sources for task %s", task_id)
        else:
            source_ids = list(dict.fromkeys([*source_ids, *[r.source_id for r in results if r.chunks]]))
            if not source_ids:
                # Search found nothing relevant enough to store (relevance floor): answer
                # from the papers the project already holds instead of reading nothing.
                progress(task_id, stage_message(
                    4, "no new relevant papers found; continuing with the papers already in this project..."))
                source_ids = await _existing_source_ids(pool, project_id, source_ids)

    if row["mode"] == "closed_repository" or not online:
        progress(task_id, stage_message(2, "skipped — no online search for this work package"))
        progress(task_id, stage_message(3, "skipped — no API calls"))
        progress(task_id, stage_message(
            4, f"{len(source_ids)} source(s) already in this project"))
    progress(task_id, stage_message(5, f"selecting the best passages from {len(source_ids)} source(s)..."))

    # 2. Passages: the best passage of each source, in reading order, within the evidence token budget.
    # The query embed is one short encode; bound it generously so a wedged embedder fails the run
    # plainly here instead of hanging it until the run cap. Completion beats speed, so the bound
    # is far above anything a healthy encode needs.
    try:
        q = await asyncio.wait_for(
            asyncio.to_thread(embedder.embed_query, search_text(project, wp)), 600)
    except asyncio.TimeoutError:
        raise RuntimeError("The research could not finish. Run it again.") from None
    hits = [h for h in await store.search_per_source(pool, q, source_ids, cfg.evidence_passages_per_source)
            if h.intact()]
    best = max((h.similarity for h in hits), default=None)
    if best is None:
        progress(task_id, stage_message(7, "0 findings — no passage matches this work package yet"))
        await _finish(pool, task_id, "complete", statement="No passage in the sources matches this work package yet.",
                      models=run_models)
        await _add_references(pool, task_id, [])
        return
    if best < cfg.similarity_threshold and cfg.similarity_gate == "strict":
        progress(task_id, stage_message(7, "0 findings — no passage is close enough, so no model was asked"))
        await _finish(pool, task_id, "complete", models=run_models,
                      statement="No passage is close enough to the work package, so no model was asked.")
        return
    # Lenient gate: loose matches go to the models; the quote check removes whatever the sources do not support.
    ordered = reading_order(hits, cfg.evidence_passages_per_source)
    meta = await store.fetch_chunks(pool, [h.chunk_id for h in ordered])
    chunks = []
    for h in ordered:
        m = meta[h.chunk_id]
        label = (m["title"] or m["filename"] or "untitled") + (f", doi:{m['doi']}" if m["doi"] else "")
        chunks.append(ContextChunk(h.chunk_id, h.text, label, h.page_start, h.page_end, h.sha256))
    chunks, _trimmed = fit_to_budget(chunks, cfg.evidence_context_token_budget)
    papers_read = len({c.label for c in chunks})

    # 3. Both models read the passages; model A also judges the two answers (as in /ask). The pair is the
    #    project's stored panel, falling back to the global pair when the panel cannot be built — in which case
    #    the run's labels say which models actually ran.
    await check_budget(pool, project_id)
    llms, panel_used = await load_project_llms(pool, project_id)
    if panel_used is None:
        run_models = configured_models()
    # The total is known now (the papers in context), but no per-paper done exists: the models read them all in
    # one call, so papers_done stays null and Home shows no percent here rather than a faked one.
    progress(task_id, stage_message(
        6, f"Model A ({run_models['model_a']['label']}) and Model B "
           f"({run_models['model_b']['label']}) reading {papers_read} papers; Model A judges"),
        counts={"papers_done": None, "papers_total": papers_read})
    meter = Meter(llms)
    a, b = meter.llms
    vcfg = VerifyConfig(cfg.fuzzy_threshold, cfg.min_quote_tokens, cfg.min_support, cfg.strict_numbers)
    try:
        result = await run_dual(question, chunks, a, b, judge=a, verify=vcfg, lenient=cfg.judge_lenient)
    except CrossCheckFailed:
        # Handed up to _run_guarded, which retries the whole run after a pause (models are often busy for a minute).
        await meter.record(pool, project_id, requested_by, "evidence")
        raise
    await meter.record(pool, project_id, requested_by, "evidence")

    # 4. Evidence items: one per claim the judge kept, numbered per project.
    items = await _build_items(pool, result)
    # Nothing verified, but papers were read: keep the closest passages as pending items, so the library shows them.
    fallback = not items and bool(ordered)
    if fallback:
        items = fallback_items(_fallback_passages(ordered, meta))
    progress(task_id, stage_message(7, f"{len(items)} finding(s)"))
    async with pool.acquire() as conn, conn.transaction():
        run_id = await conn.fetchval("SELECT id FROM evidence_runs WHERE task_id=$1", task_id)
        await store_items(conn, run_id, task_id, project_id, items)
        # The papers the run read belong to this work package, so the source register counts them.
        for source_id in read_source_ids(ordered, meta):
            await conn.execute(
                "INSERT INTO task_sources (task_id, source_id) VALUES ($1, $2) ON CONFLICT DO NOTHING", task_id, source_id)
    models = run_models
    await _finish(pool, task_id, "complete", statement=result.statement or (UNVERIFIED_NOTE if fallback else None),
                  papers_read=papers_read, models=models, dual=result)
    await _add_references(pool, task_id, items)
    await audit(pool, project_id, requested_by or project_id, "evidence.run", "task", task_id,
                items=len(items), papers_read=papers_read)


def read_source_ids(hits, meta) -> list[UUID]:
    """The distinct sources (papers, documents) the run read, in reading order."""
    out: list[UUID] = []
    for h in hits:
        m = meta.get(h.chunk_id)
        if m is not None and m["source_id"] not in out:
            out.append(m["source_id"])
    return out


async def store_items(conn, run_id, task_id: UUID, project_id: UUID, items: list[dict[str, Any]]) -> None:
    """Replace a work package's evidence items. Numbers continue the project's sequence ("Evidence 007")."""
    await conn.execute("DELETE FROM evidence_items WHERE task_id=$1", task_id)
    offset = await conn.fetchval(
        "SELECT COALESCE(max(seq), 0) FROM evidence_items WHERE project_id=$1 AND task_id<>$2", project_id, task_id)
    for seq, item in enumerate(items, start=offset + 1):
        await conn.execute(
            """INSERT INTO evidence_items (run_id, task_id, project_id, seq, claim_text, quote, status, found_by,
                   confirmed, chunk_ids, source_id, source_title, doi, source_url, origin, pub_year, accessed_on,
                   technology, operating_conditions, limitations, relevance_note, impact, confidence)
               VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19,$20,$21,$22,$23)""",
            run_id, task_id, project_id, seq, item["claim_text"], item["quote"], item["status"],
            item["found_by"], item["confirmed"], item["chunk_ids"], item["source_id"], item["source_title"],
            item["doi"], item["source_url"], item["origin"], item["pub_year"], item["accessed_on"],
            item.get("technology"), item.get("operating_conditions"), item.get("limitations"),
            item.get("relevance_note"), item.get("impact"), item.get("confidence"))


UNVERIFIED_NOTE = "No claim could be verified against the sources. The closest passages are listed as unverified evidence."


def _fallback_passages(hits, meta) -> list[dict[str, Any]]:
    """The passages a run read, with the source fields the library shows."""
    rows = []
    for h in hits:
        m = meta.get(h.chunk_id)
        if m is None:
            continue
        rows.append({"chunk_id": h.chunk_id, "text": h.text, "source_id": m["source_id"],
                     "source_title": m["title"] or m["filename"] or "untitled",
                     "doi": m["doi"], "source_url": (f"https://doi.org/{m['doi']}" if m["doi"] else m["source_url"]),
                     "origin": str(m["origin"]) if m["origin"] is not None else None})
    return rows


def fallback_items(passages: list[dict[str, Any]], limit: int = 6) -> list[dict[str, Any]]:
    """The closest passages as PENDING evidence items: visible, labelled, never presented as verified claims."""
    today = datetime.now(timezone.utc).date()
    out = []
    for p in passages[:limit]:
        text = " ".join(str(p.get("text") or "").split())
        out.append({
            "claim_text": f"Closest passage, not verified: {text[:240]}", "quote": "", "status": "pending",
            "found_by": [], "confirmed": False, "chunk_ids": [p["chunk_id"]], "source_id": p.get("source_id"),
            "source_title": p.get("source_title"), "doi": p.get("doi"), "source_url": p.get("source_url"),
            "origin": p.get("origin"), "pub_year": p.get("pub_year"), "accessed_on": today,
        })
    return out


async def _build_items(pool, result) -> list[dict[str, Any]]:
    chunk_ids = list({cid for claim in result.claims for cid in claim.chunk_ids})
    chunk_rows = await store.fetch_chunks(pool, [UUID(str(c)) for c in chunk_ids])
    source_ids = list({r["source_id"] for r in chunk_rows.values()})
    years = {r["id"]: r["year"] for r in await pool.fetch(
        "SELECT id, year FROM sources WHERE id = ANY($1::uuid[])", source_ids)} if source_ids else {}
    out = []
    for claim in result.claims:
        ids = [UUID(str(c)) for c in claim.chunk_ids]
        first = chunk_rows.get(ids[0]) if ids else None
        found_by = sorted({m for m, checks in result.checks.items() for c in checks
                           if c.verified and (c.quote == claim.quote or c.claim_text == claim.text)})
        source_id = first["source_id"] if first else None
        fields = extract_finding_fields(claim.text, claim.quote or "", confirmed=bool(claim.confirmed),
                                        found_by=found_by)
        out.append({
            **fields,
            "claim_text": claim.text, "quote": claim.quote or "",
            "status": "verified" if claim.confirmed else "pending",
            "found_by": found_by, "confirmed": bool(claim.confirmed), "chunk_ids": ids,
            "source_id": source_id,
            "source_title": (first["title"] or first["filename"] or "untitled") if first else None,
            "doi": first["doi"] if first else None,
            "source_url": (f"https://doi.org/{first['doi']}" if first["doi"] else first["source_url"]) if first else None,
            "origin": str(first["origin"]) if first else None,
            "pub_year": years.get(source_id),
            "accessed_on": datetime.now(timezone.utc).date(),
        })
    return out


# ---- references in the work package document ------------------------------------------------------------------

def _text_block(kind: str, text: str, level: int | None = None) -> dict[str, Any]:
    node: dict[str, Any] = {"type": kind, "content": [{"type": "text", "text": text[:600]}]}
    if level:
        node["attrs"] = {"level": level}
    return node


FINDINGS_HEADING = "Findings"


def _source_key(item: dict[str, Any]) -> str:
    """One key per source: findings and the reference list number sources with the same key, so [n] always matches."""
    return str(item.get("source_id") or item.get("source_title"))


def _findings_lines(items: list[dict[str, Any]]) -> list[str]:
    """One line per finding: the claim with the [n] number of its source (numbered in order of first appearance),
    plus " (single review)" when the claim was not confirmed by both models. The tiptap and SFDT paths share
    this, so the two formats can never disagree about a finding's text. Lines are capped at 600 characters, the
    same cap the tiptap path applies."""
    if not items:
        return ["No findings yet."]
    numbers: dict[str, int] = {}
    for it in items:
        numbers.setdefault(_source_key(it), len(numbers) + 1)
    lines = []
    for it in items:
        note = "" if it.get("confirmed") else " (single review)"
        lines.append(f"{it['claim_text']} [{numbers[_source_key(it)]}]{note}"[:600])
    return lines


def findings_block(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The Findings section: each claim with the [n] number of its source (numbered in order of first appearance)."""
    heading = _text_block("heading", FINDINGS_HEADING, level=2)
    if not items:
        return [heading, _text_block("paragraph", "No findings yet.")]
    entries = [{"type": "listItem", "content": [_text_block("paragraph", text)]} for text in _findings_lines(items)]
    return [heading, {"type": "bulletList", "content": entries}]


def _section_end(content: list[dict[str, Any]], start: int) -> int:
    """Index just after the section that starts at `start` (a heading): up to the next heading of the same or higher level."""
    level = (content[start].get("attrs") or {}).get("level", 2)
    for j in range(start + 1, len(content)):
        node = content[j]
        if node.get("type") == "heading" and (node.get("attrs") or {}).get("level", 2) <= level:
            return j
    return len(content)


def sync_sections(content: list[dict[str, Any]], findings: list[dict[str, Any]],
                  references: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Replace only the generated sections (Findings, Evidence references). Everything the user wrote is kept, in
    place. Findings go where the old Findings section was (or before the references, when there is none); the
    references go at the end."""
    out = list(content)
    at = None
    for title in (REFERENCES_HEADING, FINDINGS_HEADING):     # references first, so the findings position is read after it
        start = next((k for k, n in enumerate(out)
                      if n.get("type") == "heading" and _plain(n).strip() == title), None)
        if start is None:
            continue
        if title == FINDINGS_HEADING:
            at = start
        del out[start:_section_end(out, start)]
    pos = len(out) if at is None else at
    return out[:pos] + findings + out[pos:] + references


# ---- Findings in SFDT documents (saved from the editor) -------------------------------------------------------

def _sfdt_text(block: Any) -> str:
    """The text of one SFDT block: its inlines joined (comment markers carry no text and add nothing)."""
    if not isinstance(block, dict):
        return ""
    return "".join(i.get("text", "") for i in block.get("inlines") or [] if isinstance(i, dict))


def _sfdt_heading_level(block: Any) -> int | None:
    """The heading level of an SFDT block from its style ("Heading 1" -> 1, "Title" -> 0), else None. A block
    without a paragraph style is not a heading, so it never ends a section."""
    if not isinstance(block, dict):
        return None
    fmt = block.get("paragraphFormat")
    style = fmt.get("styleName") if isinstance(fmt, dict) else None
    if style == "Title":
        return 0
    if isinstance(style, str) and style.startswith("Heading "):
        try:
            level = int(style[len("Heading "):])
        except ValueError:
            return None
        return level if level in (1, 2, 3) else None
    return None


def _sfdt_paragraph(text: str, bullet: bool = False) -> dict[str, Any]:
    """One SFDT paragraph block, in the shape tiptapToSfdt writes: a Normal paragraph, bullets with a "• " prefix."""
    return {"paragraphFormat": {"styleName": "Normal"},
            "inlines": [{"text": ("• " + text) if bullet else text}]}


def sync_sfdt_findings(body: str, items: list[dict[str, Any]]) -> str | None:
    """Replace the Findings section of an SFDT document with the fresh findings, in place. Returns the re-serialized
    document, or None when the document must be left untouched: unparseable JSON, no sections, a section whose
    blocks are not a list, no Findings heading, or any other shape this cannot safely handle. Never raises, so a
    failed refresh cannot fail the evidence run. Only the Findings section changes — the heading stays, everything
    before it and from the next heading of the same or higher level on stays, and the rest of the document (page
    setup, styles, comments, other sections) is kept as parsed. The references section is NOT written into SFDT
    documents (see _add_references)."""
    try:
        doc = json.loads(body or "null")
        if not isinstance(doc, dict) or not isinstance(doc.get("sections"), list) or not doc["sections"]:
            return None
        lines = _findings_lines(items)
        for section in doc["sections"]:
            if not isinstance(section, dict) or not isinstance(section.get("blocks"), list):
                return None
            blocks = section["blocks"]
            start = next((k for k, b in enumerate(blocks)
                          if _sfdt_heading_level(b) is not None and _sfdt_text(b).strip() == FINDINGS_HEADING), None)
            if start is None:
                continue
            level = _sfdt_heading_level(blocks[start])
            end = len(blocks)
            for j in range(start + 1, len(blocks)):
                other = _sfdt_heading_level(blocks[j])
                if other is not None and other <= level:
                    end = j
                    break
            fresh = [_sfdt_paragraph(line, bullet=bool(items)) for line in lines]
            section["blocks"] = blocks[:start + 1] + fresh + blocks[end:]
            return json.dumps(doc)
        return None
    except (ValueError, AttributeError, TypeError, KeyError):
        return None


def references_block(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A heading and one numbered entry per source the evidence cites."""
    seen: dict[str, dict[str, Any]] = {}
    for it in items:
        key = _source_key(it)
        entry = seen.setdefault(key, {"title": it.get("source_title") or "untitled", "year": it.get("pub_year"),
                                      "ref": it.get("doi") or it.get("source_url") or "",
                                      "accessed": it.get("accessed_on"), "both": False})
        entry["both"] = entry["both"] or bool(it.get("confirmed"))
    nodes = [_text_block("heading", REFERENCES_HEADING, level=2)]
    if not seen:
        nodes.append(_text_block("paragraph", "No evidence has been found for this work package yet."))
        return nodes
    entries = []
    for n, e in enumerate(seen.values(), start=1):
        year = f" ({e['year']})" if e["year"] else ""
        ref = f" {e['ref']}." if e["ref"] else ""
        accessed = f" Accessed {e['accessed']}." if e["accessed"] else ""
        verdict = "independently corroborated" if e["both"] else "single review"
        entries.append({"type": "listItem", "content": [_text_block(
            "paragraph", f"[{n}] {e['title']}{year}.{ref}{accessed} {verdict}.")]})
    nodes.append({"type": "bulletList", "content": entries})
    return nodes


async def _add_references(pool, task_id: UUID, items: list[dict[str, Any]]) -> None:
    """Put the references at the end of the work package document, replacing an earlier list. For tiptap documents
    the Findings section is refreshed too. For SFDT documents (saved from the editor) only the Findings section is
    refreshed — the references section is not written into SFDT, so references_added here means the run updated
    the document (its Findings); the references themselves stay on the Evidence page and under 'Insert references'.
    A document in any other format, or an SFDT document whose shape cannot be handled safely (sync_sfdt_findings
    returns None), is left untouched, and a failed refresh never fails the evidence run."""
    block = references_block(items)
    for _ in range(2):                                   # one retry if someone saved in between
        row = await pool.fetchrow("SELECT body, format, version FROM work_package_documents WHERE task_id=$1", task_id)
        if row is None or row["format"] not in ("tiptap", "sfdt"):
            await pool.execute("UPDATE evidence_runs SET references_added=false WHERE task_id=$1", task_id)
            return
        if row["format"] == "sfdt":
            new_body = sync_sfdt_findings(row["body"], items)
            if new_body is None:
                await pool.execute("UPDATE evidence_runs SET references_added=false WHERE task_id=$1", task_id)
                return
            try:
                validate_sfdt(new_body)
            except ValueError:
                await pool.execute("UPDATE evidence_runs SET references_added=false WHERE task_id=$1", task_id)
                return
        else:
            try:
                doc = json.loads(row["body"] or "null")
                content = doc.get("content") or []
            except (ValueError, AttributeError):
                await pool.execute("UPDATE evidence_runs SET references_added=false WHERE task_id=$1", task_id)
                return
            new_body = json.dumps({"type": "doc", "content": sync_sections(content, findings_block(items), block)})
            try:
                validate_rich_document(new_body)
            except ValueError:
                await pool.execute("UPDATE evidence_runs SET references_added=false WHERE task_id=$1", task_id)
                return
        status = await pool.execute(
            """UPDATE work_package_documents SET body=$2, version=version+1, updated_at=now()
               WHERE task_id=$1 AND version=$3""", task_id, new_body, row["version"])
        if status.endswith(" 1"):
            await pool.execute("UPDATE evidence_runs SET references_added=true WHERE task_id=$1", task_id)
            return
    await pool.execute("UPDATE evidence_runs SET references_added=false WHERE task_id=$1", task_id)


def _plain(node: dict[str, Any]) -> str:
    return "".join(c.get("text", "") for c in node.get("content") or [] if isinstance(c, dict))


# ---- API ------------------------------------------------------------------------------------------------------

def _run_out(r) -> dict[str, Any]:
    d = dict(r)
    d["models"] = json.loads(d["models"]) if isinstance(d.get("models"), str) else (d.get("models") or {})
    d["queries"] = json.loads(d["queries"]) if isinstance(d.get("queries"), str) else (d.get("queries") or [])
    for k in ("task_id", "project_id", "id"):
        if d.get(k) is not None:
            d[k] = str(d[k])
    for k in ("started_at", "finished_at"):
        if isinstance(d.get(k), datetime):
            d[k] = d[k].isoformat()
    return d


def _item_out(r) -> dict[str, Any]:
    d = dict(r)
    for k in ("id", "task_id", "project_id", "source_id"):
        if d.get(k) is not None:
            d[k] = str(d[k])
    d["chunk_ids"] = [str(c) for c in d.get("chunk_ids") or []]
    d["evidence_id"] = f"Evidence {d.pop('seq'):03d}"
    d["created_at"] = d["created_at"].isoformat() if d.get("created_at") else None
    d["accessed_on"] = d["accessed_on"].isoformat() if isinstance(d.get("accessed_on"), date) else None
    return d


_ITEM_SQL = """SELECT i.id, i.task_id, i.project_id, i.seq, i.claim_text, i.quote, i.status, i.found_by, i.confirmed,
                      i.chunk_ids, i.source_id, i.source_title, i.doi, i.source_url, i.origin, i.pub_year, i.accessed_on,
                      i.technology, i.operating_conditions, i.limitations, i.relevance_note, i.impact, i.confidence,
                      i.created_at, w.code AS work_package_code, w.title AS work_package_title,
                      s.category AS source_category
               FROM evidence_items i JOIN tasks t ON t.id = i.task_id
               LEFT JOIN work_packages w ON w.id = t.work_package_id
               LEFT JOIN sources s ON s.id = i.source_id"""


@router.get("/projects/{project_id}/evidence")
async def project_evidence(q: str | None = None, work_package: str | None = None, model: str | None = None,
                           status: str | None = None, project=Depends(project_for_user), pool=Depends(get_pool)):
    """Evidence Library: totals, the runs of every work package, and the evidence items (with filters)."""
    pid = project["id"]
    sources = await pool.fetchval(
        "SELECT count(*) FROM sources WHERE project_id=$1 AND (in_library OR origin='user_upload')", pid)
    # Every work package appears, even one whose research never started (status 'not_started'), so the page
    # always offers a Run button for it.
    runs = await pool.fetch(
        """SELECT t.id AS task_id, t.project_id, COALESCE(r.status, 'not_started') AS status, r.question,
                  r.statement, COALESCE(r.papers_read, 0) AS papers_read, r.models, r.error,
                  COALESCE(r.references_added, false) AS references_added,
                  r.started_at, r.finished_at, r.queries, w.code, w.title AS work_package_title
           FROM tasks t JOIN work_packages w ON w.id = t.work_package_id
           LEFT JOIN evidence_runs r ON r.task_id = t.id
           WHERE t.project_id=$1 ORDER BY w.code NULLS LAST, r.started_at NULLS FIRST""", pid)
    clauses, args = ["i.project_id = $1"], [pid]
    if q and q.strip():
        args.append(f"%{q.strip()}%")
        clauses.append(f"(i.claim_text ILIKE ${len(args)} OR i.quote ILIKE ${len(args)} OR i.source_title ILIKE ${len(args)})")
    if work_package:
        args.append(work_package)
        clauses.append(f"(i.task_id::text = ${len(args)} OR w.code = ${len(args)})")
    if model in ("model_a", "model_b"):
        args.append(model)
        clauses.append(f"${len(args)} = ANY(i.found_by)")
    if status in ("verified", "pending"):
        args.append(status)
        clauses.append(f"i.status = ${len(args)}")
    rows = await pool.fetch(f"{_ITEM_SQL} WHERE {' AND '.join(clauses)} ORDER BY i.seq", *args)
    everything = await pool.fetch("SELECT status FROM evidence_items WHERE project_id=$1", pid)
    counts = await _source_counts(pool, pid)
    runs_out = [_run_out(r) for r in runs]
    for run in runs_out:
        run["sources"] = counts.get(run["task_id"], {"papers": 0, "uploads": 0})
    items_out = [_item_out(r) for r in rows]
    return {
        "summary": {
            "total_sources": sources,
            "claims_supported": sum(r["status"] == "verified" for r in everything),
            "need_verification": sum(r["status"] == "pending" for r in everything),
        },
        "models": configured_models(),
        "runs": runs_out,
        "items": items_out,
        "measurements": measurements_for(items_out),
    }


async def _source_counts(pool, project_id: UUID) -> dict[str, dict[str, int]]:
    """Per work package: the papers it selected, and the documents uploaded to it (the source register counts)."""
    rows = await pool.fetch(
        """SELECT ts.task_id, s.origin::text AS origin, count(*) AS n
           FROM task_sources ts JOIN sources s ON s.id = ts.source_id JOIN tasks t ON t.id = ts.task_id
           WHERE t.project_id=$1 GROUP BY ts.task_id, s.origin""", project_id)
    out: dict[str, dict[str, int]] = {}
    for r in rows:
        counts = out.setdefault(str(r["task_id"]), {"papers": 0, "uploads": 0})
        counts["uploads" if r["origin"] == "user_upload" else "papers"] += r["n"]
    return out


@router.get("/tasks/{task_id}/evidence")
async def task_evidence(task_id: UUID, user: UUID = Depends(require_user), pool=Depends(get_pool)):
    await task_for_user(pool, task_id, user, "viewer")
    run = await pool.fetchrow(
        """SELECT task_id, status, question, statement, papers_read, models, error, references_added, started_at,
                  finished_at, queries, model_a, model_b, judge, disagreement FROM evidence_runs WHERE task_id=$1""", task_id)
    rows = await pool.fetch(f"{_ITEM_SQL} WHERE i.task_id=$1 ORDER BY i.seq", task_id)
    if run is None:
        return {"run": None, "items": [_item_out(r) for r in rows]}
    row = dict(run)
    out = _run_out(row)
    model_a, model_b = _jsonb(row.get("model_a")), _jsonb(row.get("model_b"))
    # The labels stay (the Evidence page reads models[k].label); the breakdown fields join them, so one
    # object serves both the label chips and the side-by-side drafts. Runs made before migration 026, and
    # runs that ended before the models were asked, have no stored dual result: models stays labels-only,
    # and disagreement / judge are null.
    for key, breakdown in _dual_breakdown(model_a, model_b).items():
        out["models"].setdefault(key, {}).update(breakdown)
    out["disagreement"] = _jsonb(row.get("disagreement"))
    out["judge"] = _jsonb(row.get("judge"))
    chunk_ids = _dual_chunk_ids(model_a, model_b, out["disagreement"])
    chunks = await store.fetch_chunks(pool, [UUID(str(c)) for c in chunk_ids]) if chunk_ids else {}
    out["chunks"] = _chunk_meta_from_rows(chunks)
    return {"run": out, "items": [_item_out(r) for r in rows]}


@router.post("/tasks/{task_id}/evidence/run", status_code=202)
async def run_task_evidence(task_id: UUID, user: UUID = Depends(require_user), pool=Depends(get_pool)):
    """Run (or run again) the research for one work package."""
    task = await task_for_user(pool, task_id, user, "researcher")
    queued = await schedule_runs(pool, task["project_id"], [task_id], user)
    if not queued:
        raise HTTPException(409, "This work package is already being researched.")
    return {"task_id": str(task_id), "status": "queued"}


@router.post("/tasks/{task_id}/evidence/cancel")
async def cancel_task_evidence(task_id: UUID, user: UUID = Depends(require_user), pool=Depends(get_pool)):
    """Cancel the research currently running for one work package. The run is marked failed with a plain
    reason, so the chat shows the error with Retry; the thread and its history are kept. Same access
    check as starting a run: only a researcher on the project may cancel it."""
    await task_for_user(pool, task_id, user, "researcher")
    return await _cancel_live_run(task_id, pool)


@router.get("/tasks/{task_id}/evidence/references")
async def task_references(task_id: UUID, user: UUID = Depends(require_user), pool=Depends(get_pool)):
    """The references block for one work package, as rich text, for the Workspace's 'Insert references' action.
    Declared before the item route so 'references' is not read as an item id."""
    await task_for_user(pool, task_id, user, "viewer")
    rows = await pool.fetch(f"{_ITEM_SQL} WHERE i.task_id=$1 ORDER BY i.seq", task_id)
    return {"heading": REFERENCES_HEADING,
            "doc": {"type": "doc", "content": references_block([dict(r) for r in rows])}}


@router.get("/tasks/{task_id}/evidence/report")
async def task_report(task_id: UUID, user: UUID = Depends(require_user), pool=Depends(get_pool)):
    """The gate report for one work package: research outcome, evidence, sources, measurements and the audit trail.
    Approval is shown as not recorded: this app has no approval step to report on."""
    await task_for_user(pool, task_id, user, "viewer")
    wp = await pool.fetchrow(
        """SELECT w.code, w.title, w.stage, w.due_date FROM tasks t
           LEFT JOIN work_packages w ON w.id = t.work_package_id WHERE t.id=$1""", task_id)
    run = await pool.fetchrow(
        """SELECT status, statement, papers_read, error, started_at, finished_at FROM evidence_runs WHERE task_id=$1""",
        task_id)
    items = [_item_out(r) for r in await pool.fetch(f"{_ITEM_SQL} WHERE i.task_id=$1 ORDER BY i.seq", task_id)]
    sources = await pool.fetch(
        """SELECT s.title, s.doi, s.origin::text AS origin, s.year, s.source_url
           FROM task_sources ts JOIN sources s ON s.id = ts.source_id WHERE ts.task_id=$1 ORDER BY s.title""", task_id)
    audit_rows = await pool.fetch(
        """SELECT created_at, action, detail FROM audit_log
           WHERE target_type='task' AND target_id=$1 AND action LIKE 'evidence.%' ORDER BY id""", str(task_id))

    def iso(value):
        return value.isoformat() if value else None

    verified = sum(i["status"] == "verified" for i in items)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "work_package": {"code": wp["code"] if wp else None, "title": wp["title"] if wp else None,
                         "stage": wp["stage"] if wp else None, "due_date": iso(wp["due_date"]) if wp else None},
        "research": {"status": run["status"] if run else "not_started", "statement": run["statement"] if run else None,
                     "papers_read": run["papers_read"] if run else 0, "error": run["error"] if run else None,
                     "started_at": iso(run["started_at"]) if run else None,
                     "finished_at": iso(run["finished_at"]) if run else None},
        "approval": {"status": "not_recorded", "note": "No approval has been recorded for this work package."},
        "evidence": {"total": len(items), "verified": verified, "pending": len(items) - verified, "items": items},
        "measurements": measurements_for(items),
        "sources": [{"title": s["title"], "doi": s["doi"], "origin": s["origin"], "year": s["year"],
                     "url": s["source_url"]} for s in sources],
        "audit": [{"at": iso(a["created_at"]), "action": a["action"]} for a in audit_rows],
    }


@router.get("/tasks/{task_id}/evidence/{item_id}")
async def evidence_detail(task_id: UUID, item_id: UUID, user: UUID = Depends(require_user), pool=Depends(get_pool)):
    """One evidence item with the passages it cites (text, page, seal) and the judge's statement."""
    await task_for_user(pool, task_id, user, "viewer")
    row = await pool.fetchrow(f"{_ITEM_SQL} WHERE i.id=$1 AND i.task_id=$2", item_id, task_id)
    if row is None:
        raise HTTPException(404, "evidence item not found")
    chunks = await store.fetch_chunks(pool, list(row["chunk_ids"] or []))
    run = await pool.fetchrow("SELECT statement, models FROM evidence_runs WHERE task_id=$1", task_id)
    return {
        "item": _item_out(row),
        "passages": [{"chunk_id": str(cid), "source_title": c["title"] or c["filename"], "page_start": c["page_start"],
                      "page_end": c["page_end"], "sha256": c["sha256"], "text": c["text"]}
                     for cid, c in chunks.items()],
        "statement": run["statement"] if run else None,
        "models": (json.loads(run["models"]) if isinstance(run["models"], str) else run["models"]) if run else {},
    }
