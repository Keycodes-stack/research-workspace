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
from .queries import deterministic_queries_with_angles
from .research_settings import project_research_settings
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


_SEVERITIES = ("high", "medium", "low")
_RELEVANCE = ("direct", "indirect", "weak")


def parse_assessment(raw: str) -> dict | None:
    """Parse a model signal assessment; anything malformed returns None (signal still stands)."""
    if not raw:
        return None
    match = re.search(r"\{.*\}", raw, re.S)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    summary = re.sub(r"\s+", " ", str(data.get("summary") or "")).strip()[:300]
    if not summary:
        return None
    severity = str(data.get("severity") or "medium").lower()
    relevance = str(data.get("relevance") or "indirect").lower()
    confidence = str(data.get("confidence") or "medium").lower()
    impact = re.sub(r"\s+", " ", str(data.get("impact") or "")).strip()[:300]
    return {
        "summary": summary,
        "impact": impact or None,
        "severity": severity if severity in _SEVERITIES else "medium",
        "relevance": relevance if relevance in _RELEVANCE else "indirect",
        "confidence": confidence if confidence in _SEVERITIES else "medium",
    }


async def assess_signal(llms, project_name: str, objective: str, paper,
                        affected_claims: list[str]) -> dict | None:
    """Ask Model A (then Model B) how much a new paper matters. Review flag only: the
    assessment never changes findings or a decision. Any failure returns None."""
    if not llms:
        return None
    system = ("You assess new research evidence for a feasibility project. Reply with one JSON "
              "object only, no other text. Judge only from the title/abstract given; do not "
              "invent results the abstract does not state.")
    claims = "\n".join(f"- {c[:220]}" for c in affected_claims[:5]) or "- (none matched)"
    user = (f"Project: {project_name}\nObjective: {(objective or '')[:400]}\n\n"
            f"New paper: {paper.title}\nYear: {paper.year or 'unknown'}\n"
            f"Abstract: {(paper.abstract or 'No abstract available.')[:1200]}\n\n"
            f"Existing findings it may affect:\n{claims}\n\n"
            'Reply JSON: {"summary": "one plain line: what this paper adds", '
            '"impact": "one line: which conclusion it could change or support, or empty", '
            '"severity": "high|medium|low (how urgently a human should review)", '
            '"relevance": "direct|indirect|weak", "confidence": "high|medium|low"}')
    for llm in llms:
        if llm is None:
            continue
        try:
            raw = await asyncio.wait_for(llm.complete(system, user), 45)
        except Exception:
            continue
        parsed = parse_assessment(raw)
        if parsed:
            parsed["model"] = getattr(llm, "name", "model")
            return parsed
    return None


BACKFILL_LIMIT = 50  # unassessed signals assessed per check, oldest first


async def backfill_assessments(pool, project_id: UUID, llms, project_name: str,
                               objective: str, items: list[dict]) -> dict:
    """Assess signals stored without a model assessment (older checks capped assessment
    at 10, and a model outage leaves signals unassessed). Every unassessed signal is
    tried, oldest first, up to BACKFILL_LIMIT per check so one check stays bounded;
    the rest are retried on the next check. A failure leaves the signal unassessed,
    never marked assessed. Returns {backfilled, unassessed_remaining}."""
    if not llms:
        remaining = await pool.fetchval(
            "SELECT count(*) FROM evidence_signals WHERE project_id=$1 AND assessment IS NULL",
            project_id)
        return {"backfilled": 0, "unassessed_remaining": remaining or 0}
    rows = await pool.fetch(
        """SELECT id, title, detail, affected_item_ids FROM evidence_signals
           WHERE project_id=$1 AND assessment IS NULL ORDER BY created_at LIMIT $2""",
        project_id, BACKFILL_LIMIT)
    by_id = {str(i["id"]): i for i in items}
    backfilled = 0
    for row in rows:
        claims = [by_id[str(x)]["claim_text"] for x in (row["affected_item_ids"] or [])
                  if str(x) in by_id]
        paper = type("SignalPaper", (), {
            "title": row["title"], "year": None,
            "abstract": row["detail"] or "No abstract stored for this signal."})()
        assessment = await assess_signal(llms, project_name, objective, paper, claims)
        if not assessment:
            continue
        await pool.execute(
            """UPDATE evidence_signals SET assessment=$2::jsonb, assessed_at=now()
               WHERE id=$1 AND assessment IS NULL""",
            row["id"], json.dumps(assessment))
        backfilled += 1
    remaining = await pool.fetchval(
        "SELECT count(*) FROM evidence_signals WHERE project_id=$1 AND assessment IS NULL",
        project_id)
    return {"backfilled": backfilled, "unassessed_remaining": remaining or 0}


async def ensure_settings(pool, project_id: UUID) -> dict:
    row = await pool.fetchrow(
        """INSERT INTO project_monitoring (project_id, next_check_at)
           VALUES ($1, now() + interval '24 hours')
           ON CONFLICT (project_id) DO UPDATE SET project_id = EXCLUDED.project_id
           RETURNING *""", project_id)
    return dict(row)


async def check_project(pool, embedder, project_id: UUID, llms=None) -> dict:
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
    angled = deterministic_queries_with_angles(topic)
    queries = [q for _angle, q in angled]
    angles = [angle for angle, _q in angled]
    research = await project_research_settings(pool, project_id)
    found = await search_papers_multi(queries, contact_email=cfg.contact_email, limit=50,
                                      angles=angles, providers=research.get("providers"),
                                      categories=research.get("categories"))
    papers, _reranked = await rerank_by_similarity(embedder, topic, found.papers)
    known = await pool.fetch("SELECT doi, title FROM sources WHERE project_id=$1", project_id)
    known_dois = {r["doi"] for r in known if r["doi"]}
    known_titles = {normalize_title(r["title"]) for r in known if r["title"]}
    items = [dict(r) for r in await pool.fetch(
        """SELECT id, claim_text, technology, operating_conditions, confidence
           FROM evidence_items WHERE project_id=$1""", project_id)]
    by_id = {str(i["id"]): i for i in items}
    new_signals = 0
    assessed = 0
    for paper in papers:
        if (paper.doi and paper.doi in known_dois) or normalize_title(paper.title) in known_titles:
            continue
        category = (paper.category if getattr(paper, "provider", None) == "public_web"
                    else classify_source(paper.title, paper.venue, paper.source_url,
                                         paper.abstract, getattr(paper, "provider", None)))
        dedupe = hashlib.sha256((paper.doi or normalize_title(paper.title)).encode()).hexdigest()
        affected = affected_findings(paper.title, paper.abstract, items)
        detail = ("New evidence found by monitoring. "
                  + (f"It may affect {len(affected)} existing finding(s); review before relying on them."
                     if affected else "No existing finding looks directly affected."))
        exists = await pool.fetchval(
            "SELECT 1 FROM evidence_signals WHERE project_id=$1 AND dedupe_key=$2",
            project_id, dedupe)
        if exists:
            continue
        assessment = None
        if llms:
            claims = [by_id[x]["claim_text"] for x in affected if x in by_id]
            assessment = await assess_signal(
                llms, project["name"], project["business_objective"] or "", paper, claims)
            if assessment:
                assessed += 1
        strength = paper.relevance if 0 < (paper.relevance or 0) <= 1 else None
        inserted = await pool.fetchval(
            """INSERT INTO evidence_signals (project_id, kind, title, detail, source_doi, source_url,
                   category, affected_item_ids, dedupe_key, assessment, angle, provider,
                   strength, assessed_at)
               VALUES ($1, 'new_source', $2, $3, $4, $5, $6, $7::uuid[], $8, $9::jsonb,
                       $10, $11, $12, CASE WHEN $9::jsonb IS NULL THEN NULL ELSE now() END)
               ON CONFLICT (project_id, dedupe_key) DO NOTHING RETURNING id""",
            project_id, paper.title[:500], detail, paper.doi,
            paper.source_url or (f"https://doi.org/{paper.doi}" if paper.doi else None),
            category, [UUID(x) for x in affected], dedupe,
            json.dumps(assessment) if assessment else None,
            getattr(paper, "angle", "") or None,
            getattr(paper, "provider", None), strength)
        if inserted:
            new_signals += 1
    # Older unassessed signals get their assessment now, on the same check.
    backfill = await backfill_assessments(
        pool, project_id, llms, project["name"], project["business_objective"] or "", items)
    now = datetime.now(timezone.utc)
    await pool.execute(
        """UPDATE project_monitoring SET last_checked_at=$2, next_check_at=$3,
               last_result=$4, updated_at=now() WHERE project_id=$1""",
        project_id, now, now + timedelta(hours=settings["interval_hours"]),
        f"Checked {len(queries)} queries, {len(papers)} relevant papers, {new_signals} new signal(s), "
        f"{assessed} model-assessed, {backfill['backfilled']} older signal(s) assessed, "
        f"{backfill['unassessed_remaining']} still unassessed.")
    return {"checked": True, "queries": queries, "angles": angles, "relevant": len(papers),
            "new_signals": new_signals, "assessed": assessed,
            "backfilled": backfill["backfilled"],
            "unassessed_remaining": backfill["unassessed_remaining"]}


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
                    llms = None
                    try:
                        from .deps import get_llms
                        llms = get_llms()
                    except Exception:
                        llms = None
                    await check_project(pool, get_embedder(), row["project_id"], llms=llms)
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
                      "detail": f"{len(pending)} finding(s) are supported by a single review and need verification."})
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
