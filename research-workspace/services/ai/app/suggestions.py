"""Follow-up question suggestions for the chat.

Two routes, one shape ({suggestions: [str, ...]}, 1-2 questions):
- the ask response carries deterministic suggestions built from the answer's claims
  (no extra model call, so answering never waits on them);
- POST /projects/{project_id}/suggestions asks the project's Model A (fallback B) for
  sharper follow-ups from a question/answer pair, with the same deterministic fallback
  when no model answers. It never fails the chat: any model problem returns the fallback.
"""
import asyncio
import json
import logging
import re
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from .access import project_with
from .auth import require_user
from .clients import get_pool
from .governance import Meter, check_budget
from .research_settings import load_project_llms
from .retrieval.pipeline import search_query

log = logging.getLogger(__name__)
router = APIRouter(tags=["suggestions"])


def _topic(question: str) -> str:
    words = search_query(question or "").split()
    return " ".join(words[:6]) or "this topic"


def deterministic_suggestions(question: str, claims: list[str] | None = None,
                              answer: str | None = None) -> list[str]:
    """1-2 follow-up questions from the question and what the answer actually found.
    Pure, for tests. Never repeats the question itself."""
    topic = _topic(question)
    text = f"{question or ''} {answer or ''} {' '.join(claims or [])}".lower()
    if claims:
        out = [f"What are the main risks and limitations for {topic}?"]
        if "steel" in text or "composite" in text:
            out.append("How does this compare with carbon steel on cost and lifecycle?")
        elif "cost" in text or "payback" in text:
            out.append("What would change the cost or payback conclusion?")
        else:
            out.append("What evidence would change this conclusion?")
    else:
        out = [f"What sources should be added to answer questions about {topic}?",
               "Can you search online papers for this question?"]
    asked = " ".join((question or "").lower().split())
    return [s for s in out if " ".join(s.lower().split()) != asked][:2]


def parse_suggestions(raw: str, question: str) -> list[str]:
    """Clean a model reply into at most 2 short questions. Anything unusable -> []."""
    if not raw:
        return []
    match = re.search(r"\[.*\]", raw, re.S)
    try:
        parsed = json.loads(match.group(0)) if match else []
    except ValueError:
        return []
    if not isinstance(parsed, list):
        return []
    asked = " ".join((question or "").lower().split())
    out: list[str] = []
    for item in parsed:
        if not isinstance(item, str):
            continue
        text = re.sub(r"\s+", " ", item).strip(" \"'")[:160]
        if len(text) < 10 or " ".join(text.lower().split()) == asked:
            continue
        if not text.endswith("?"):
            text += "?"
        if text not in out:
            out.append(text)
        if len(out) == 2:
            break
    return out


class SuggestionsIn(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    answer: str = Field(default="", max_length=20000)


@router.post("/projects/{project_id}/suggestions")
async def follow_up_suggestions(body: SuggestionsIn,
                                project=Depends(project_with("researcher")),
                                user: UUID = Depends(require_user), pool=Depends(get_pool)):
    """1-2 next questions for a chat answer. Model A first, then B, then deterministic."""
    pid = project["id"]
    fallback = deterministic_suggestions(body.question, answer=body.answer)
    try:
        llms, _panel = await load_project_llms(pool, pid)
        await check_budget(pool, pid)
    except Exception:
        return {"suggestions": fallback}
    meter = Meter(llms)
    system = ("You suggest follow-up research questions. Reply with a JSON array of exactly "
              "2 short questions only, no other text. Base them only on the question and "
              "answer given; do not invent facts.")
    user_text = (f"Question: {body.question[:1000]}\n\nAnswer: {body.answer[:3000]}\n\n"
                 "Write 2 follow-up questions a researcher would ask next about this answer: "
                 "one about risks or limitations, one about comparison, cost, or what "
                 "evidence is still missing.")
    suggestions: list[str] = []
    for llm in meter.llms:
        try:
            raw = await asyncio.wait_for(llm.complete(system, user_text), 30)
        except Exception:
            continue
        suggestions = parse_suggestions(raw, body.question)
        if suggestions:
            break
    try:
        await meter.record(pool, pid, user, "suggestions")
    except Exception:
        log.exception("could not record suggestions usage for project %s", pid)
    return {"suggestions": suggestions or fallback}
