"""Final document workspace: document versions + chat thread about the document.

The chat answers only from the selected final document version and the project's
findings/evidence. Model A leads, Model B is the fallback; when neither can
answer from the evidence the reply says so plainly instead of inventing facts.
History is stored per project (migration 030) and survives new research runs:
a new run creates a new draft version, old approved versions stay listed.
"""
import asyncio
import json
import logging
import re
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .access import check_role, project_for_user, role_in
from .auth import require_user
from .clients import get_pool
from .governance import Meter, check_budget
from .monitoring import LIMITATIONS_NOTE
from .research_settings import load_project_llms
from .routes_monitoring import _final_document_out, _out
from .suggestions import deterministic_suggestions
from .word_export import validate_sfdt

log = logging.getLogger(__name__)
router = APIRouter(tags=["final-document"])

NO_EVIDENCE = ("The final document and its evidence do not answer this question. "
               "There is no evidence for it in this project yet — run more research "
               "or add sources, then ask again.")

def unwrap_answer(answer: str) -> str:
    """Models sometimes reply with a JSON blob despite the plain-text instruction.
    Flatten it to plain sentences; non-JSON answers pass through unchanged."""
    text = answer.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    if not text.startswith("{"):
        return answer
    try:
        data = json.loads(text)
    except ValueError:
        return answer
    lines: list[str] = []

    def walk(value):
        if isinstance(value, str):
            lines.append(value)
        elif isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, dict):
            for item in value.values():
                walk(item)

    walk(data)
    return "\n".join(lines) if lines else answer


def _msg_out(row) -> dict:
    d = dict(row)
    for k, v in list(d.items()):
        if isinstance(v, UUID):
            d[k] = str(v)
        elif isinstance(v, datetime):
            d[k] = v.isoformat()
        elif isinstance(v, str) and k == "citations":
            try:
                d[k] = json.loads(v)
            except ValueError:
                d[k] = []
    if d.get("role") == "assistant" and isinstance(d.get("content"), str):
        d["content"] = unwrap_answer(d["content"])
    return d


async def _report(pool, pid, report_id: UUID | None):
    if report_id is not None:
        row = await pool.fetchrow(
            "SELECT * FROM decision_reports WHERE id=$1 AND project_id=$2", report_id, pid)
        if row is None:
            raise HTTPException(404, "document version not found")
        return row
    return await pool.fetchrow(
        "SELECT * FROM decision_reports WHERE project_id=$1 ORDER BY created_at DESC LIMIT 1", pid)


@router.get("/projects/{project_id}/decision/versions")
async def decision_versions(project=Depends(project_for_user), pool=Depends(get_pool)):
    """Every final document version, newest first — drafts and approved alike."""
    rows = await pool.fetch(
        """SELECT id, recommendation, status, approved_at, created_at,
                  (final_document IS NOT NULL) AS has_document,
                  cardinality(evidence_ids) AS findings
           FROM decision_reports WHERE project_id=$1 ORDER BY created_at DESC""",
        project["id"])
    return {"versions": [_out(r) for r in rows]}


@router.get("/projects/{project_id}/decision/{report_id}")
async def decision_version(report_id: UUID, project=Depends(project_for_user),
                           pool=Depends(get_pool)):
    """One document version by id, so an old approved document can be reopened."""
    row = await _report(pool, project["id"], report_id)
    report = _out(row)
    return {"report": report, "limitations_note": LIMITATIONS_NOTE,
            "final_document": await _final_document_out(pool, project["id"], report)}


@router.get("/projects/{project_id}/final-document/chat")
async def final_document_chat_history(project=Depends(project_for_user), pool=Depends(get_pool)):
    rows = await pool.fetch(
        """SELECT * FROM final_document_messages WHERE project_id=$1
           ORDER BY created_at ASC LIMIT 200""", project["id"])
    return {"messages": [_msg_out(r) for r in rows]}


class ChatIn(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    report_id: UUID | None = None


def _evidence_block(findings: list[dict]) -> str:
    lines = []
    for f in findings:
        label = f"Evidence {int(f['seq']):03d}" if f.get("seq") else "Evidence"
        src = f.get("source_title") or ""
        doi = f" (DOI {f['doi']})" if f.get("doi") else ""
        lines.append(f"[{label}] {f['claim_text']} — source: {src}{doi}")
    return "\n".join(lines)


def extract_citations(answer: str, findings: list[dict]) -> list[dict]:
    """Citations the answer actually used: [Evidence 012] markers matched to findings."""
    by_seq = {int(f["seq"]): f for f in findings if f.get("seq")}
    out, seen = [], set()
    for m in re.finditer(r"\[?Evidence\s+0*(\d+)\]?", answer):
        seq = int(m.group(1))
        if seq in by_seq and seq not in seen:
            seen.add(seq)
            f = by_seq[seq]
            out.append({"seq": seq, "label": f"Evidence {seq:03d}",
                        "claim": f["claim_text"], "source_title": f.get("source_title"),
                        "doi": f.get("doi"), "source_url": f.get("source_url")})
    return out





@router.post("/projects/{project_id}/final-document/chat")
async def final_document_chat(body: ChatIn, project=Depends(project_for_user),
                              user: UUID = Depends(require_user), pool=Depends(get_pool)):
    check_role(await role_in(pool, project["id"], user), "researcher")
    pid = project["id"]
    row = await _report(pool, pid, body.report_id)
    if row is None:
        raise HTTPException(404, "no final document yet")
    report = _out(row)
    question = body.question.strip()

    findings = [dict(r) for r in await pool.fetch(
        """SELECT i.seq, i.claim_text, i.quote, i.status, i.confirmed,
                  s.title AS source_title, s.doi, s.source_url
           FROM evidence_items i LEFT JOIN sources s ON s.id = i.source_id
           WHERE i.project_id=$1 ORDER BY i.seq LIMIT 80""", pid)]
    history = [dict(r) for r in await pool.fetch(
        """SELECT role, content FROM final_document_messages WHERE project_id=$1
           ORDER BY created_at DESC LIMIT 6""", pid)][::-1]

    document_text = (report.get("final_document") or report.get("summary") or "")[:24000]
    system = (
        "You answer questions about one final research document. Use ONLY the document "
        "and the evidence list given. Cite every factual claim with its marker like "
        "[Evidence 012]. If the document and evidence do not answer the question, reply "
        f"exactly: \"{NO_EVIDENCE}\" Never invent facts, numbers, sources or citations. "
        "Answer in the language of the question, short and plain. Plain text only, never JSON. "
        "Write citation markers exactly like [Evidence 012], with square brackets.")
    user_text = (
        f"Recommendation: {report['recommendation']} ({report['status']})\n\n"
        f"FINAL DOCUMENT:\n{document_text}\n\n"
        f"EVIDENCE:\n{_evidence_block(findings)}\n\n"
        + ("".join(f"{h['role']}: {h['content'][:500]}\n" for h in history))
        + f"\nQuestion: {question}")

    answer, model = None, None
    try:
        llms, _panel = await load_project_llms(pool, pid)
        await check_budget(pool, pid)
        meter = Meter(llms)
        for llm in meter.llms:  # Model A first, Model B fallback
            try:
                raw = await asyncio.wait_for(llm.complete(system, user_text), 90)
            except Exception:
                continue
            if raw and raw.strip():
                answer, model = raw.strip(), getattr(llm, "name", None)
                break
        try:
            await meter.record(pool, pid, user, "final_document_chat")
        except Exception:
            log.exception("could not record final document chat usage for project %s", pid)
    except Exception:
        log.exception("final document chat models unavailable for project %s", pid)
    if not answer:
        answer = ("The models could not answer just now. Please try again in a moment.")
        model = None

    answer = unwrap_answer(answer)
    answer = re.sub(r"(?<!\[)Evidence\s+(\d{3})(?!\])", r"[Evidence \1]", answer)
    citations = extract_citations(answer, findings)
    user_row = await pool.fetchrow(
        """INSERT INTO final_document_messages (project_id, report_id, role, content, created_by)
           VALUES ($1, $2, 'user', $3, $4) RETURNING *""",
        pid, row["id"], question, user)
    asst_row = await pool.fetchrow(
        """INSERT INTO final_document_messages
               (project_id, report_id, role, content, citations, model, created_by)
           VALUES ($1, $2, 'assistant', $3, $4::jsonb, $5, $6) RETURNING *""",
        pid, row["id"], answer, json.dumps(citations), model, user)
    return {"messages": [_msg_out(user_row), _msg_out(asst_row)],
            "answer": answer, "citations": citations, "model": model,
            "suggestions": deterministic_suggestions(
                question, claims=[c["claim"] for c in citations], answer=answer)}


class FinalDocEditIn(BaseModel):
    body: str = Field(max_length=2_000_000)
    base_version: int = Field(ge=0)


@router.put("/projects/{project_id}/decision/{report_id}/document")
async def save_final_document_edit(report_id: UUID, body: FinalDocEditIn,
                                   project=Depends(project_for_user),
                                   user: UUID = Depends(require_user), pool=Depends(get_pool)):
    """Save a Word-editor edit of the final document (SFDT, same format and
    validation as the work package document). A draft is updated in place with
    a version check; editing an APPROVED document never overwrites it — the
    edit lands as a new draft version (edited_from points back), so the
    approved original stays in the versions list exactly as approved."""
    check_role(await role_in(pool, project["id"], user), "researcher")
    try:
        validate_sfdt(body.body)
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(422, f"Document not saved: {exc}")
    row = await _report(pool, project["id"], report_id)
    if row["status"] == "approved":
        new = await pool.fetchrow(
            """INSERT INTO decision_reports
                   (project_id, recommendation, summary, risks, evidence_ids, status,
                    final_document, final_document_model, edited_sfdt, edited_version,
                    edited_at, edited_by, edited_from)
               VALUES ($1,$2,$3,$4::jsonb,$5,'draft',$6,$7,$8,1,now(),$9,$10)
               RETURNING *""",
            row["project_id"], row["recommendation"], row["summary"],
            row["risks"] if isinstance(row["risks"], str) else json.dumps(row["risks"]),
            row["evidence_ids"], row["final_document"], row["final_document_model"],
            body.body, user, row["id"])
        return {"report": _out(new), "created_new_version": True}
    updated = await pool.fetchrow(
        """UPDATE decision_reports
           SET edited_sfdt=$3, edited_version=edited_version+1, edited_at=now(),
               edited_by=$4, updated_at=now()
           WHERE id=$1 AND project_id=$2 AND edited_version=$5
           RETURNING *""",
        report_id, project["id"], body.body, user, body.base_version)
    if updated is None:
        raise HTTPException(409, "This document was changed by someone else. Reload it before saving.")
    return {"report": _out(updated), "created_new_version": False}
