"""Evidence monitoring: scheduled re-search per project, new-evidence signals, decision reports.

A signal is a review flag only. Monitoring never changes findings, documents, or a decision —
it tells a human that new evidence exists and which findings it may affect.
"""
import asyncio
import hashlib
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from uuid import UUID

from .categories import classify_source
from .config import get_settings
from .queries import deterministic_queries
from .relevance import normalize_title, rerank_by_similarity
from .retrieval.pipeline import search_papers_multi

log = logging.getLogger(__name__)

LIMITATIONS_NOTE = ("Feasibility-stage assessment based on published research and public information. "
                    "No ADNOC/ADRIC internal data and no laboratory validation are included, so this "
                    "is not an engineering qualification or an ADNOC approval.")


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) > 3}


def affected_findings(paper_title: str, paper_abstract: str | None, items: list[dict]) -> list[str]:
    """Findings whose claim shares significant words with the new paper (review candidates)."""
    paper_words = _words(f"{paper_title} {paper_abstract or ''}")
    out = []
    for item in items:
        claim_words = _words(item.get("claim_text") or "")
        if claim_words and len(paper_words & claim_words) >= 3:
            out.append(str(item["id"]))
    return out[:20]


async def ensure_settings(pool, project_id: UUID) -> dict:
    row = await pool.fetchrow(
        """INSERT INTO project_monitoring (project_id, next_check_at)
           VALUES ($1, now() + interval '24 hours')
           ON CONFLICT (project_id) DO UPDATE SET project_id = EXCLUDED.project_id
           RETURNING *""", project_id)
    return dict(row)


async def check_project(pool, embedder, project_id: UUID) -> dict:
    """One monitoring check: re-search the project's topics, flag sources the project does not
    have yet as signals. Stores nothing into sources/findings — review first, ingest on a run."""
    cfg = get_settings()
    settings = await ensure_settings(pool, project_id)
    project = await pool.fetchrow(
        "SELECT id, name, business_objective FROM projects WHERE id=$1", project_id)
    if project is None:
        return {"checked": False, "reason": "project not found", "new_signals": 0}
    wps = await pool.fetch(
        "SELECT title FROM work_packages WHERE project_id=$1 ORDER BY code NULLS LAST LIMIT 6", project_id)
    topic = " ".join(x for x in [project["business_objective"] or project["name"],
                                 *[w["title"] for w in wps]] if x)[:300]
    queries = deterministic_queries(topic)
    found = await search_papers_multi(queries, contact_email=cfg.contact_email, limit=50)
    papers, _reranked = await rerank_by_similarity(embedder, topic, found.papers)
    known = await pool.fetch("SELECT doi, title FROM sources WHERE project_id=$1", project_id)
    known_dois = {r["doi"] for r in known if r["doi"]}
    known_titles = {normalize_title(r["title"]) for r in known if r["title"]}
    items = [dict(r) for r in await pool.fetch(
        "SELECT id, claim_text FROM evidence_items WHERE project_id=$1", project_id)]
    new_signals = 0
    for paper in papers:
        if (paper.doi and paper.doi in known_dois) or normalize_title(paper.title) in known_titles:
            continue
        category = classify_source(paper.title, paper.venue, paper.source_url, paper.abstract,
                                   getattr(paper, "provider", None))
        dedupe = hashlib.sha256((paper.doi or normalize_title(paper.title)).encode()).hexdigest()
        affected = affected_findings(paper.title, paper.abstract, items)
        detail = ("New evidence found by monitoring. "
                  + (f"It may affect {len(affected)} existing finding(s); review before relying on them."
                     if affected else "No existing finding looks directly affected."))
        inserted = await pool.fetchval(
            """INSERT INTO evidence_signals (project_id, kind, title, detail, source_doi, source_url,
                   category, affected_item_ids, dedupe_key)
               VALUES ($1, 'new_source', $2, $3, $4, $5, $6, $7::uuid[], $8)
               ON CONFLICT (project_id, dedupe_key) DO NOTHING RETURNING id""",
            project_id, paper.title[:500], detail, paper.doi,
            paper.source_url or (f"https://doi.org/{paper.doi}" if paper.doi else None),
            category, [UUID(x) for x in affected], dedupe)
        if inserted:
            new_signals += 1
    now = datetime.now(timezone.utc)
    await pool.execute(
        """UPDATE project_monitoring SET last_checked_at=$2, next_check_at=$3,
               last_result=$4, updated_at=now() WHERE project_id=$1""",
        project_id, now, now + timedelta(hours=settings["interval_hours"]),
        f"Checked {len(queries)} queries, {len(papers)} relevant papers, {new_signals} new signal(s).")
    return {"checked": True, "queries": queries, "relevant": len(papers), "new_signals": new_signals}


async def monitoring_loop(get_pool, get_embedder) -> None:
    """Background scheduler: every 10 minutes, check projects whose next check is due."""
    while True:
        try:
            await asyncio.sleep(600)
            pool = await get_pool()
            due = await pool.fetch(
                """SELECT project_id FROM project_monitoring
                   WHERE enabled AND next_check_at IS NOT NULL AND next_check_at <= now() LIMIT 5""")
            for row in due:
                try:
                    await check_project(pool, get_embedder(), row["project_id"])
                except Exception:
                    log.exception("monitoring check failed for project %s", row["project_id"])
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("monitoring loop error")


def decide(items: list[dict], unread_signals: int) -> tuple[str, list[dict]]:
    """Deterministic Go / Conditional Go / No-Go from verified evidence, with a risk register.
    The recommendation is a draft until a human approves it."""
    verified = [i for i in items if i.get("status") == "verified"]
    confirmed = [i for i in verified if i.get("confirmed")]
    pending = [i for i in items if i.get("status") == "pending"]
    risks = []
    if not items:
        risks.append({"risk": "No evidence yet", "detail": "No research findings exist for this project.",
                      "severity": "high"})
        return "no_go", risks
    if pending:
        risks.append({"risk": "Unverified findings", "severity": "medium",
                      "detail": f"{len(pending)} finding(s) are supported by one model only and need verification."})
    if unread_signals:
        risks.append({"risk": "New evidence not reviewed", "severity": "medium",
                      "detail": f"{unread_signals} monitoring signal(s) are unread; conclusions may be outdated."})
    risks.append({"risk": "No internal data or lab validation", "severity": "high",
                  "detail": "Published evidence only; operating-condition qualification still needs "
                            "authorized internal data and laboratory/field testing."})
    if len(confirmed) >= 5 and not unread_signals:
        return "conditional_go", risks
    if len(verified) >= 3:
        return "conditional_go", risks
    return "no_go", risks
