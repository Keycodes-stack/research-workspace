"""Canvas recommendations (Item 4). The AI proposes ONE concrete document update from a trigger — a project
signal or a Q&A pair from the work package's Ask threads or the project's chat — and the user approves it; only
the apply endpoint then touches the document, one proposal at a time, under the same optimistic concurrency
(base_version, 409 on stale) as the document PUT endpoint. Nothing here auto-applies: no background job, no run
hook, no signal-scan side effect writes to a document. The setup Q&A is a project chat thread ("Project setup",
stored at project creation by create_project_complete), so it is read here like any other chat Q&A; a project
created before that fix has no such thread and simply shows no setup questions."""
import asyncio
import json
import logging
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field

from .access import task_for_user
from .auth import require_user
from .clients import get_pool
from .config import get_settings
from .deps import get_project_llms
from .evidence import (
    FINDINGS_HEADING, REFERENCES_HEADING, _plain, _section_end,
    _sfdt_heading_level, _sfdt_paragraph, _sfdt_text,
)
from .evidence_filing import build_sfdt_finding_paragraph, extract_cite_id, file_claim
from .governance import Meter, audit, check_budget
from .orchestration.schema import ParseError, extract_json
from .routes_signals import signal_for_user
from .routes_tasks import _complete_fast
from .word_export import rich_text, sfdt_paragraphs, validate_rich_document, validate_sfdt

log = logging.getLogger(__name__)
router = APIRouter(tags=["canvas"])

MAX_PROPOSED_CHARS = 4000
MAX_DOC_CHARS = 200_000

CANVAS_SYSTEM = """You are a research assistant proposing ONE update to a work package document.
You are given the document's current text, one trigger (a verified signal with its evidence quotes, or one
question with its answer), and an optional user instruction. Propose exactly one concrete update, or none.
Rules: use ONLY facts stated in the trigger or already in the document — never invent a number, date, name,
finding or claim the trigger does not support. The proposed text must be the exact text to insert or replace,
quoted or closely paraphrased from the trigger. If the trigger adds nothing concrete to the document, or what
it says is already in the document, propose nothing and say why in one plain sentence.
Return only one JSON object: {"proposal": {"summary": "one plain sentence, what changes and why",
"target": "findings" or "section", "section_title": "required when target is section, else omit",
"proposed_text": "the exact text to insert or replace",
"apply_mode": "append_finding" (target findings) or "insert_section" or "replace_section" (target section)}
or null, "reason": "one plain sentence when proposal is null, else omit"}.
For a signal about a new fact, prefer target findings with apply_mode append_finding. For a question whose
answer belongs under its own heading, use insert_section with a short section_title taken from the question.
Use replace_section only when the trigger corrects or supersedes text already under that section; section_title
must then be the exact heading already in the document."""

CANVAS_JUDGE_SYSTEM = """You are the cross-checker for canvas proposals. Two independent models each proposed
one document update (or none) from the same trigger and document; their drafts are given below as JSON.
Merge them into ONE JSON object with exactly the keys proposal and reason, the same shape the drafts have.
Keep the proposal that is concretely grounded in the trigger; where the drafts disagree, keep the one whose
proposed_text is quoted or closely paraphrased from the trigger and drop the other. Never invent a number, date,
name, finding or claim, and never keep a proposal whose text is not supported by the trigger. If neither draft
proposes a grounded update, set proposal to null and give one plain-sentence reason. Return only one JSON object
with keys: proposal, reason."""


# ---- shared helpers -------------------------------------------------------------------------------

async def _document(pool, task_id: UUID):
    return await pool.fetchrow(
        "SELECT body, format, version, updated_at FROM work_package_documents WHERE task_id=$1", task_id)


def _doc_text(body: str, fmt: str) -> str:
    """The document as plain text, for the model prompt and the already-present check."""
    if fmt == "tiptap":
        try:
            return rich_text(body)
        except Exception:
            return ""
    if fmt == "sfdt":
        return "\n".join(sfdt_paragraphs(body))
    return body or ""


def _doc_headings(body: str, fmt: str) -> list[str]:
    """Headings already in the document (tiptap levels 1-3, SFDT long-form headings), for replace validation."""
    out: list[str] = []
    try:
        if fmt == "tiptap":
            for node in (json.loads(body or "null") or {}).get("content") or []:
                if node.get("type") == "heading" and _plain(node).strip():
                    out.append(_plain(node).strip())
        elif fmt == "sfdt":
            doc = json.loads(body or "null")
            for section in doc.get("sections") or []:
                if not isinstance(section, dict):
                    continue
                for block in section.get("blocks") or []:
                    if _sfdt_heading_level(block) is not None and _sfdt_text(block).strip():
                        out.append(_sfdt_text(block).strip())
    except (ValueError, AttributeError, TypeError, KeyError):
        return []
    return out


def _norm(text: str) -> str:
    return " ".join((text or "").lower().split())


def _validate_proposal(proposal: Any, doc_text: str, headings: list[str]) -> tuple[dict | None, str | None]:
    """Server-side shape + grounding checks on a model proposal. Returns (proposal, None) or (None, reason)."""
    if not isinstance(proposal, dict):
        return None, "the models did not propose a document update for this trigger."
    summary = (proposal.get("summary") or "").strip()
    text = (proposal.get("proposed_text") or "").strip()
    target = proposal.get("target")
    mode = proposal.get("apply_mode")
    title = (proposal.get("section_title") or "").strip()
    if not summary or not text:
        return None, "the models did not propose a concrete document update for this trigger."
    if len(text) > MAX_PROPOSED_CHARS:
        return None, "the proposed update is too long to apply safely."
    if target not in ("findings", "section") or mode not in ("append_finding", "insert_section", "replace_section"):
        return None, "the proposed update is not in a form the document can apply."
    if target == "findings" and mode != "append_finding":
        return None, "a finding can only be appended to the Findings section."
    if target == "section" and mode == "append_finding":
        return None, "a section update cannot be appended as a finding."
    if target == "section" and not title:
        return None, "the proposed section has no heading."
    if mode == "replace_section" and title.lower() not in [h.lower() for h in headings]:
        return None, f"the section '{title}' is not in the document, so there is nothing to replace."
    if _norm(text) and _norm(text) in _norm(doc_text):
        return None, "the document already says this, so there is nothing to add."
    clean = {"summary": summary[:500], "target": target, "proposed_text": text, "apply_mode": mode}
    if title:
        clean["section_title"] = title[:200]
    return clean, None


async def complete_canvas_dual_with_judge(llms, system: str, prompt: str) -> dict:
    """The dual-model + judge pattern from routes_tasks.complete_intake_dual_with_judge, with a canvas-shaped
    judge: Model A and Model B draft independently in parallel, then the judge — Model A, falling back to Model B
    — merges the two drafts into one. One model answering alone is used as-is; both failing raises LLMError; a
    judge that fails or returns invalid JSON falls back to Model A's draft, since two valid drafts already exist."""
    from .orchestration.llm import LLMError

    cfg = get_settings()
    if len(llms) < 2:
        raw = await _complete_fast(llms[0], system, prompt, cfg.intake_model_timeout_s)
        return extract_json(raw)

    async def ask_one(llm) -> dict:
        raw = await _complete_fast(llm, system, prompt, cfg.intake_model_timeout_s)
        return extract_json(raw)

    outcomes = await asyncio.gather(*(ask_one(llm) for llm in llms[:2]), return_exceptions=True)
    drafts: list[dict] = []
    failures: list[str] = []
    for llm, outcome in zip(llms[:2], outcomes):
        if isinstance(outcome, dict):
            drafts.append(outcome)
        else:
            failures.append(f"{getattr(llm, 'name', 'model')}: {str(outcome)[:160]}")
    if not drafts:
        raise LLMError("; ".join(failures) or "no model answered")
    if len(drafts) == 1:
        return drafts[0]
    a_draft, b_draft = drafts
    judge_prompt = "\n\n".join([
        "Candidate draft from Model A (JSON):\n" + json.dumps(a_draft, ensure_ascii=False, default=str)[:20_000],
        "Candidate draft from Model B (JSON):\n" + json.dumps(b_draft, ensure_ascii=False, default=str)[:20_000],
        'Return JSON: {"proposal": {...} or null, "reason": "one plain sentence when proposal is null"}',
    ])
    for judge in llms[:2]:  # Model A judges; Model B judges if A cannot, as in run_dual
        try:
            merged = extract_json(await _complete_fast(
                judge, CANVAS_JUDGE_SYSTEM, judge_prompt, cfg.intake_model_timeout_s))
        except Exception as exc:  # a failed judge must not lose two valid drafts
            log.warning("canvas judge %s failed: %s", getattr(judge, "name", "model"), str(exc)[:200])
            continue
        if isinstance(merged, dict):
            return merged
        log.warning("canvas judge returned a non-object; using Model A's draft")
    log.warning("canvas judge unavailable; using Model A's draft")
    return a_draft


def _pairs(rows) -> list[dict]:
    """User questions with the assistant answer that follows each one, in thread order.

    The similarity/answer metadata columns are optional: the canvas list query selects them,
    but the recommendation trigger queries select only id/role/content. A missing column must
    never 500 the recommendation flow — use .get() (asyncpg Record and plain dict both support it)."""
    pairs, open_pair = [], None
    for r in rows:
        if r["role"] == "user":
            if open_pair is not None:
                pairs.append(open_pair)
            created = r.get("created_at")
            open_pair = {"question_id": str(r["id"]), "question": r["content"], "answer_id": None,
                         "answer": None, "answer_kind": None, "top_similarity": r.get("top_similarity"),
                         "created_at": created.isoformat() if created else None}
        elif r["role"] == "assistant" and open_pair is not None:
            open_pair.update({"answer_id": str(r["id"]), "answer": r["content"],
                              "answer_kind": r.get("answer_kind")})
            pairs.append(open_pair)
            open_pair = None
    if open_pair is not None:
        pairs.append(open_pair)
    return pairs


async def _thread_qa(pool, thread_ids: list[UUID], source: str) -> list[dict]:
    """One flat item per Q&A pair, matching the Canvas UI shape (CanvasQuestion): id is the user message
    id, so it doubles as the recommendation trigger id; source is "ask" for this task's Ask threads,
    "chat" for project chats."""
    out = []
    for tid in thread_ids:
        row = await pool.fetchrow("SELECT id, title FROM threads WHERE id=$1", tid)
        rows = await pool.fetch(
            """SELECT id, role::text AS role, content, answer_kind::text AS answer_kind, top_similarity, created_at
               FROM messages WHERE thread_id=$1 ORDER BY created_at, id""", tid)
        for p in _pairs(rows):
            out.append({"id": p["question_id"], "thread_id": str(tid),
                        "title": row["title"] if row else None, "question": p["question"],
                        "answer": p["answer"] or "", "source": source,
                        "created_at": p["created_at"]})
    return out


# ---- 1. canvas context ----------------------------------------------------------------------------

@router.get("/tasks/{task_id}/canvas")
async def get_canvas(task_id: UUID, user: UUID = Depends(require_user), pool=Depends(get_pool)):
    """Everything the Canvas UI needs in one read-only call: this task's Ask Q&A and the project's chat Q&A
    as one flat list, newest first (source "ask" for this task's Ask threads, "chat" for project chats —
    including the "Project setup" thread the wizard's answered questions are stored in), and the project's
    signals still new or promoted."""
    task = await task_for_user(pool, task_id, user, "researcher")
    doc = await _document(pool, task_id)
    ask_threads = [r["id"] for r in await pool.fetch(
        "SELECT id FROM threads WHERE task_id=$1 ORDER BY created_at", task_id)]
    chat_threads = [r["id"] for r in await pool.fetch(
        """SELECT th.id FROM threads th JOIN tasks t ON t.id = th.task_id
           WHERE t.project_id=$1 AND t.kind='chat' ORDER BY th.created_at""", task["project_id"])]
    questions = await _thread_qa(pool, ask_threads, "ask")
    questions += await _thread_qa(pool, chat_threads, "chat")
    questions.sort(key=lambda q: q["created_at"] or "", reverse=True)  # newest first, as the UI shows
    signals = await pool.fetch(
        """SELECT id, category::text AS category, text, status::text AS status,
                  confidence::text AS confidence, models_agree, source_count, merged_into, created_at
           FROM signals WHERE project_id=$1 AND status IN ('new', 'promoted')
           ORDER BY created_at DESC""", task["project_id"])
    return jsonable_encoder({
        "task_id": task_id, "project_id": task["project_id"], "title": task["title"],
        "document": {"version": doc["version"] if doc else 0, "format": doc["format"] if doc else "tiptap",
                     "updated_at": doc["updated_at"].isoformat() if doc and doc["updated_at"] else None},
        "questions": questions, "signals": [dict(r) for r in signals],
    })


# ---- 2. propose a recommendation --------------------------------------------------------------------

class TriggerIn(BaseModel):
    kind: Literal["signal", "question"]
    id: str = Field(min_length=1, max_length=64)


class RecommendIn(BaseModel):
    trigger: TriggerIn
    instruction: str | None = Field(default=None, max_length=2000)


async def _trigger_content(pool, task, trigger: TriggerIn, user: UUID) -> tuple[str, str]:
    """The trigger's content for the model prompt: (label, text). 404 when the trigger is not this task's or
    this project's, so a trigger can never leak across projects."""
    if trigger.kind == "signal":
        try:
            sid = UUID(trigger.id)
        except ValueError:
            raise HTTPException(404, "signal not found")
        s = await signal_for_user(pool, sid, user, "researcher")
        if s["project_id"] != task["project_id"]:
            raise HTTPException(404, "signal not found")
        ev = await pool.fetch(
            """SELECT e.quote, COALESCE(src.title, src.filename, 'untitled') AS label
               FROM signal_evidence e JOIN chunks c ON c.id = e.chunk_id
               JOIN sources src ON src.id = c.source_id WHERE e.signal_id=$1 ORDER BY e.model""", sid)
        lines = [f"Signal ({s['category']}, confidence {s['confidence']}): {s['text']}"]
        for e in ev:
            lines.append(f"Evidence ({e['label']}): \"{e['quote']}\"")
        return "signal", "\n".join(lines)
    # question: a user message id (paired with the assistant answer that follows it), or a thread id (its
    # latest Q&A pair). The thread must be this task's Ask thread or one of this project's chat threads.
    try:
        mid = UUID(trigger.id)
    except ValueError:
        mid = None
    if mid is not None:
        row = await pool.fetchrow(
            """SELECT m.id, m.thread_id, m.role::text AS role, th.task_id, t.project_id, t.kind::text AS kind
               FROM messages m JOIN threads th ON th.id = m.thread_id
               JOIN tasks t ON t.id = th.task_id WHERE m.id=$1""", mid)
        if row is not None:
            if row["project_id"] != task["project_id"]:
                raise HTTPException(404, "question not found")
            if row["task_id"] != task["id"] and row["kind"] != "chat":
                raise HTTPException(404, "question not found")
            msgs = await pool.fetch(
                """SELECT id, role::text AS role, content FROM messages WHERE thread_id=$1
                   ORDER BY created_at, id""", row["thread_id"])
            pair = _pairs(msgs)
            hit = next((p for p in pair
                        if p["question_id"] == str(mid) or p["answer_id"] == str(mid)), None)
            if hit is None:
                raise HTTPException(404, "question not found")
            text = f"Question: {hit['question']}"
            if hit["answer"]:
                text += f"\nAnswer: {hit['answer']}"
            return "question", text
    if mid is None:
        raise HTTPException(404, "question not found")
    row = await pool.fetchrow(
        """SELECT th.id, th.task_id, t.project_id, t.kind::text AS kind FROM threads th
           JOIN tasks t ON t.id = th.task_id WHERE th.id=$1""", mid)
    if row is None or row["project_id"] != task["project_id"]:
        raise HTTPException(404, "question not found")
    if row["task_id"] != task["id"] and row["kind"] != "chat":
        raise HTTPException(404, "question not found")
    msgs = await pool.fetch(
        """SELECT id, role::text AS role, content FROM messages WHERE thread_id=$1
           ORDER BY created_at, id""", row["id"])
    pair = _pairs(msgs)
    if not pair:
        raise HTTPException(404, "question not found")
    hit = pair[-1]
    text = f"Question: {hit['question']}"
    if hit["answer"]:
        text += f"\nAnswer: {hit['answer']}"
    return "question", text


@router.post("/tasks/{task_id}/canvas/recommendations")
async def recommend(task_id: UUID, body: RecommendIn, user: UUID = Depends(require_user),
                    pool=Depends(get_pool), llms=Depends(get_project_llms)):
    """Propose ONE concrete document update from the trigger. Reads only; no document write happens here.
    When the models cannot ground a concrete update in the trigger, returns {"proposals": []} with a plain
    reason — never a fabricated recommendation."""
    from .orchestration.llm import LLMError

    task = await task_for_user(pool, task_id, user, "researcher")
    doc = await _document(pool, task_id)
    doc_text = _doc_text(doc["body"], doc["format"]) if doc else ""
    label, trigger_text = await _trigger_content(pool, task, body.trigger, user)
    prompt = "\n\n".join([
        f"Work package: {task['title']}",
        "Current document text:\n" + (doc_text[:12_000] or "(the document is empty)"),
        f"Trigger ({label}):\n" + trigger_text[:6_000],
        ("User instruction: " + body.instruction.strip()) if body.instruction and body.instruction.strip() else "",
    ])
    await check_budget(pool, task["project_id"])
    meter = Meter(llms)
    try:
        result = await complete_canvas_dual_with_judge(meter.llms, CANVAS_SYSTEM, prompt)
    except (LLMError, ParseError) as exc:
        await meter.record(pool, task["project_id"], user, "canvas")
        raise HTTPException(503, {"error": "models_unavailable", "detail": str(exc)[:300]})
    await meter.record(pool, task["project_id"], user, "canvas")
    await audit(pool, task["project_id"], user, "canvas.recommend", "task", task_id,
                trigger_kind=body.trigger.kind, trigger_id=body.trigger.id)
    if not isinstance(result, dict):
        return {"proposals": [], "reason": "the models did not return a usable proposal; try again.",
                "document_version": doc["version"] if doc else 0}
    proposal, reason = _validate_proposal(result.get("proposal"), doc_text,
                                          _doc_headings(doc["body"], doc["format"]) if doc else [])
    if proposal is None:
        reason = reason or (result.get("reason") or "").strip() or \
            "the trigger adds nothing concrete to the document."
        return {"proposals": [], "reason": reason, "document_version": doc["version"] if doc else 0}
    return {"proposals": [proposal], "reason": None, "document_version": doc["version"] if doc else 0}


# ---- 3. apply an approved proposal ------------------------------------------------------------------

class ProposalIn(BaseModel):
    summary: str = Field(min_length=1, max_length=500)
    target: Literal["findings", "section"]
    section_title: str | None = Field(default=None, max_length=200)
    proposed_text: str = Field(min_length=1, max_length=MAX_PROPOSED_CHARS)
    apply_mode: Literal["append_finding", "insert_section", "replace_section"]


class ApplyIn(BaseModel):
    proposal: ProposalIn
    base_version: int = Field(ge=0)


def _tiptap_para(text: str) -> dict:
    return {"type": "paragraph", "content": [{"type": "text", "text": text}]}


def _tiptap_paras(text: str) -> list[dict]:
    return [_tiptap_para(p.strip()) for p in text.replace("\r\n", "\n").split("\n\n") if p.strip()] or \
        [_tiptap_para(text.strip())]


def _tiptap_heading(title: str, level: int = 2) -> dict:
    return {"type": "heading", "attrs": {"level": level},
            "content": [{"type": "text", "text": title}]}


def _tiptap_heading_index(content: list[dict], title: str) -> int | None:
    want = title.strip().lower()
    return next((k for k, n in enumerate(content)
                 if n.get("type") == "heading" and _plain(n).strip().lower() == want), None)


def _apply_tiptap(body: str, proposal: ProposalIn) -> str | None:
    """Returns the new tiptap JSON, or None when the shape cannot be safely edited."""
    try:
        doc = json.loads(body or "null")
        content = doc.get("content")
        if not isinstance(doc, dict) or doc.get("type") != "doc" or not isinstance(content, list):
            return None
    except (ValueError, AttributeError):
        return None
    content = list(content)
    text, mode = proposal.proposed_text.strip(), proposal.apply_mode
    if mode == "append_finding":
        bullet = {"type": "bulletList", "content": [
            {"type": "listItem", "content": [_tiptap_para(text)]}]}
        at = _tiptap_heading_index(content, FINDINGS_HEADING)
        if at is None:
            block = [_tiptap_heading(FINDINGS_HEADING, 2), bullet]
            ref = _tiptap_heading_index(content, REFERENCES_HEADING)
            pos = ref if ref is not None else len(content)
            content = content[:pos] + block + content[pos:]
        else:
            content = content[:_section_end(content, at)] + [bullet] + content[_section_end(content, at):]
    elif mode == "insert_section":
        block = [_tiptap_heading(proposal.section_title.strip(), 2)] + _tiptap_paras(text)
        ref = _tiptap_heading_index(content, REFERENCES_HEADING)
        pos = ref if ref is not None else len(content)
        content = content[:pos] + block + content[pos:]
    else:  # replace_section
        at = _tiptap_heading_index(content, proposal.section_title.strip())
        if at is None:
            return None
        end = _section_end(content, at)
        content = content[:at + 1] + _tiptap_paras(text) + content[end:]
    return json.dumps({"type": "doc", "content": content})


def _sfdt_heading_block(title: str, level: int = 2) -> dict:
    return {"paragraphFormat": {"styleName": f"Heading {level}"}, "inlines": [{"text": title}]}


def _sfdt_find_heading(blocks: list, title: str) -> int | None:
    want = title.strip().lower()
    return next((k for k, b in enumerate(blocks)
                 if _sfdt_heading_level(b) is not None and _sfdt_text(b).strip().lower() == want), None)


def _sfdt_section_end(blocks: list, start: int) -> int:
    level = _sfdt_heading_level(blocks[start])
    for j in range(start + 1, len(blocks)):
        other = _sfdt_heading_level(blocks[j])
        if other is not None and other <= level:
            return j
    return len(blocks)


def _apply_sfdt(body: str, proposal: ProposalIn, finding_item_id: UUID | None = None) -> str | None:
    """Long-form SFDT only (sections/blocks/inlines). The editor's optimized form (sec/b/i) is refused with
    None, as is any shape sync_sfdt_findings cannot handle — the document is left untouched.
    When finding_item_id is given, an append_finding writes the finding as a proper SFDT hyperlink field
    to that evidence item (evidence_filing.build_sfdt_finding_paragraph, the editor's own field shape)
    instead of plain text; insert_section / replace_section never take a link, and without an item id the
    append is plain text exactly as before."""
    try:
        doc = json.loads(body or "null")
        if not isinstance(doc, dict) or not isinstance(doc.get("sections"), list) or not doc["sections"]:
            return None
        for section in doc["sections"]:
            if not isinstance(section, dict) or not isinstance(section.get("blocks"), list):
                return None
    except (ValueError, AttributeError, TypeError, KeyError):
        return None
    text, mode = proposal.proposed_text.strip(), proposal.apply_mode
    paras = [_sfdt_paragraph(p) for p in text.replace("\r\n", "\n").split("\n\n") if p.strip()] or \
        [_sfdt_paragraph(text)]
    if mode == "append_finding":
        block = (build_sfdt_finding_paragraph(text, finding_item_id)
                 if finding_item_id is not None else _sfdt_paragraph(text, bullet=True))
        # Same in-place Findings handling as sync_sfdt_findings, but appending one line instead of replacing.
        for section in doc["sections"]:
            blocks = section["blocks"]
            at = _sfdt_find_heading(blocks, FINDINGS_HEADING)
            if at is None:
                continue
            end = _sfdt_section_end(blocks, at)
            section["blocks"] = blocks[:end] + [block] + blocks[end:]
            return json.dumps(doc)
        blocks = doc["sections"][0]["blocks"]
        blocks.extend([_sfdt_heading_block(FINDINGS_HEADING, 2), block])
        return json.dumps(doc)
    if mode == "insert_section":
        blocks = doc["sections"][0]["blocks"]
        blocks.extend([_sfdt_heading_block(proposal.section_title.strip(), 2)] + paras)
        return json.dumps(doc)
    # replace_section
    for section in doc["sections"]:
        blocks = section["blocks"]
        at = _sfdt_find_heading(blocks, proposal.section_title.strip())
        if at is None:
            continue
        end = _sfdt_section_end(blocks, at)
        section["blocks"] = blocks[:at + 1] + paras + blocks[end:]
        return json.dumps(doc)
    return None



async def _match_followup_chunk(pool, task_id: UUID, proposed_text: str) -> str | None:
    """The recommendation model is never told to emit a [cite: <chunk-id>] marker, so an approved
    follow-up finding arrived as plain text with no evidence hyperlink (17 Dec, Petronas canvas).
    Fallback: match the proposed text against this work package's follow-up answer claims by word
    overlap and return the best claim's first chunk id, so the finding can still be filed/linked."""
    def words(t: str) -> set[str]:
        return {w.strip(".,;:()[]").lower() for w in t.split() if len(w) > 3}
    want = words(proposed_text)
    if len(want) < 5:
        return None
    rows = await pool.fetch(
        """SELECT m.model_b_raw->'final'->'claims' AS claims
           FROM messages m JOIN threads th ON th.id = m.thread_id
           WHERE (th.task_id = $1 OR th.work_package_task_id = $1) AND m.role = 'assistant'
             AND m.model_b_raw->'final'->>'kind' = 'consensus'
           ORDER BY m.created_at DESC LIMIT 20""", task_id)
    best, best_score = None, 0.0
    for row in rows:
        claims = row["claims"]
        if isinstance(claims, str):
            claims = json.loads(claims)
        for claim in claims or []:
            chunk_ids = claim.get("chunk_ids") or []
            if not chunk_ids:
                continue
            have = words(claim.get("text") or "")
            if not have:
                continue
            score = len(want & have) / min(len(want), len(have))
            if score > best_score:
                best, best_score = str(chunk_ids[0]), score
    return best if best_score >= 0.5 else None

@router.post("/tasks/{task_id}/canvas/apply")
async def apply_proposal(task_id: UUID, body: ApplyIn, user: UUID = Depends(require_user),
                         pool=Depends(get_pool)):
    """The ONLY place a canvas recommendation touches the document: approval-gated, one proposal at a time.
    Same optimistic concurrency as the PUT endpoint — a stale base_version is refused with 409 and nothing
    changes. An uneditable document shape is refused with 422 and nothing changes."""
    task = await task_for_user(pool, task_id, user, "researcher")
    proposal = body.proposal
    doc = await _document(pool, task_id)
    if doc is None:
        raise HTTPException(422, "there is no document yet for this work package; save one first.")
    if doc["version"] != body.base_version:
        raise HTTPException(409, "This document was changed by someone else. Reload it before saving.")
    fmt = doc["format"]
    # Re-validate the proposal against the document as it is now, not as it was when proposed.
    clean, reason = _validate_proposal(proposal.model_dump(), _doc_text(doc["body"], fmt),
                                       _doc_headings(doc["body"], fmt))
    if clean is None:
        raise HTTPException(422, reason or "this proposal no longer applies to the document.")
    if fmt == "tiptap":
        new_body = _apply_tiptap(doc["body"], proposal)
        if new_body is None:
            raise HTTPException(422, "the document's shape cannot be edited safely; it was left unchanged.")
        try:
            validate_rich_document(new_body)
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(422, f"Document not saved: {exc}")
        if rich_text(doc["body"]) and not rich_text(new_body):
            raise HTTPException(409, "This save would erase the document's text. Reload the document and try again.")
    elif fmt == "sfdt":
        # append_finding only: a [cite: <chunk-id>] marker in the proposed text is a follow-up claim
        # citing a chunk, not an evidence item — file it first, so the finding arrives WITH its
        # evidence hyperlink. Filing never blocks the apply: when there is no citation, the chunk
        # cannot be resolved, or filing fails, the finding is appended as plain text exactly as
        # before. No task_sources write: the project's mode does not gate on it (open_discovery
        # reads the project's sources; see evidence_filing).
        finding_item_id = None
        if proposal.apply_mode == "append_finding":
            chunk_id = extract_cite_id(proposal.proposed_text) or \
                await _match_followup_chunk(pool, task_id, proposal.proposed_text)
            if chunk_id is not None:
                try:
                    finding_item_id = await file_claim(pool, task_id, proposal.proposed_text, chunk_id)
                except Exception:
                    log.warning("canvas apply: filing evidence for task %s failed; appending plain text",
                                task_id)
                    finding_item_id = None
        new_body = _apply_sfdt(doc["body"], proposal, finding_item_id)
        if new_body is None:
            raise HTTPException(
                422, "the document is in the editor's optimized form or a shape that cannot be edited safely; "
                     "open and save it in the workspace first, or leave it unchanged.")
        try:
            validate_sfdt(new_body)
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(422, f"Document not saved: {exc}")
    elif fmt == "plain":
        if proposal.apply_mode == "replace_section":
            raise HTTPException(422, "a plain-text document has no sections to replace.")
        sep = "\n\n" if doc["body"] else ""
        if proposal.apply_mode == "append_finding":
            new_body = doc["body"] + sep + proposal.proposed_text.strip()
        else:
            new_body = doc["body"] + sep + proposal.section_title.strip() + "\n" + proposal.proposed_text.strip()
    else:
        raise HTTPException(422, f"documents in {fmt} format cannot be edited from the canvas.")
    if len(new_body) > MAX_DOC_CHARS:
        raise HTTPException(422, "applying this update would make the document too large.")
    # Same update path as the PUT endpoint: version+1 only when the version still matches, same audit action.
    row = await pool.fetchrow(
        """UPDATE work_package_documents SET body=$2, format=$3, ai_drafted=false, version=version+1,
               updated_by=$4, updated_at=now()
           WHERE task_id=$1 AND version=$5 RETURNING version""",
        task_id, new_body, fmt, user, body.base_version,
    )
    if row is None:
        raise HTTPException(409, "This document was changed by someone else. Reload it before saving.")
    await audit(pool, task["project_id"], user, "task.document.save", "task", task_id,
                version=row["version"], source="canvas")
    return {"task_id": task_id, "version": row["version"]}
