"""Suggest additional work packages for an existing project.

Read-only, like the refine bar: the model proposes titles + briefs, the user
chooses which ones to create (POST /projects/{id}/work-packages). Nothing is
written here, and no stage is suggested — a work package's stage has no
create-time meaning (it is set later via PATCH /tasks/{id}/work-package).

Why a single model call, not the dual-model + judge intake pipeline:
POST /projects/intake drafts a whole charter, a long structured conversation
where two independent drafts cross-checked by a judge earn their cost. This
endpoint needs one short list, and its output is cleaned strictly below
(deduplicated against the project's real titles, truncated to the same limits
POST /work-packages enforces), so a judge would add latency and cost for no
extra safety. The refine precedent (single-model _complete_fast +
extract_json, soft-fail on model failure) is followed instead.
"""
import json
import logging
from typing import Any

from fastapi import APIRouter, Depends

from .access import project_with
from .auth import require_user
from .clients import get_pool
from .deps import get_llms
from .governance import Meter
from .orchestration.llm import LLMError
from .orchestration.schema import ParseError, extract_json
from .routes_tasks import _complete_fast

router = APIRouter(tags=["suggest"])
log = logging.getLogger(__name__)

MAX_SUGGESTIONS = 5
TITLE_MAX = 300    # same limit as WorkPackageIn.title
BRIEF_MAX = 10000  # same limit as WorkPackageIn.brief

SYSTEM = ("You suggest additional work packages for a research project. Reply with JSON only. "
          "Suggest work packages that cover parts of the project's scope the existing work packages "
          "do not cover yet. Never repeat an existing work package title, and never suggest a "
          "work package that is just a rename of one that already exists. Each suggestion has a "
          "short title and a brief of one to three sentences saying what the package should cover.")


def clean_suggestions(raw: Any, existing_titles: set[str]) -> list[dict[str, str]]:
    """Keep at most MAX_SUGGESTIONS title/brief pairs, within the create limits, with no title
    that duplicates an existing work package (case-insensitive) or an earlier suggestion."""
    if not isinstance(raw, list):
        return []
    existing = {t.strip().lower() for t in existing_titles if isinstance(t, str) and t.strip()}
    seen: set[str] = set()
    out: list[dict[str, str]] = []
    for item in raw:  # the cap counts kept suggestions, not raw rows: junk rows must not eat slots
        if len(out) >= MAX_SUGGESTIONS:
            break
        if not isinstance(item, dict):
            continue
        title = item.get("title")
        if not isinstance(title, str) or not title.strip():
            continue
        title = title.strip()[:TITLE_MAX]
        key = title.lower()
        if key in existing or key in seen:
            continue
        brief = item.get("brief")
        brief = brief.strip()[:BRIEF_MAX] if isinstance(brief, str) else ""
        seen.add(key)
        out.append({"title": title, "brief": brief})
    return out


@router.post("/projects/{project_id}/suggest-work-packages")
async def suggest_work_packages(project=Depends(project_with("researcher")),
                                user=Depends(require_user), pool=Depends(get_pool),
                                llms=Depends(get_llms)):
    """Suggest up to 5 additional work packages for this project. Writes nothing."""
    pid = project["id"]
    # project_with's row has no meta, so the charter is loaded separately (as refine._current does).
    proj = await pool.fetchrow("SELECT name, meta FROM projects WHERE id=$1", pid)
    meta = proj["meta"] if proj and isinstance(proj["meta"], dict) else {}
    charter = meta.get("charter") if isinstance(meta.get("charter"), dict) else {}
    existing_rows = await pool.fetch(
        "SELECT title FROM work_packages WHERE project_id=$1 ORDER BY code", pid)
    existing_titles = {r["title"] for r in existing_rows if r["title"]}

    def _text(key: str) -> str:
        value = charter.get(key)
        if isinstance(value, list):
            return "; ".join(str(v) for v in value if str(v).strip())
        return str(value).strip() if isinstance(value, str) else ""

    prompt = "\n\n".join([
        "Project:\n" + json.dumps({
            "name": proj["name"] if proj else project["name"],
            "objective": _text("objective"),
            "background": _text("background"),
            "in_scope": _text("in_scope"),
            "out_scope": _text("out_scope"),
            "deliverable": _text("deliverable"),
            "departments": _text("departments"),
        }, ensure_ascii=False),
        "Existing work packages (do not repeat these):\n" + json.dumps(sorted(existing_titles), ensure_ascii=False),
        "Suggest up to 5 additional work packages covering parts of the scope above that the existing "
        "work packages do not cover. Prefer gaps in scope over refinements of existing packages.",
        'Return JSON: {"suggestions":[{"title":"...","brief":"..."}],'
        '"reply":"one short sentence saying what the suggestions cover"}',
    ])
    meter = Meter(llms)
    llm = meter.llms[0]
    try:
        raw = await _complete_fast(llm, SYSTEM, prompt)
        result = extract_json(raw)
    except (LLMError, ParseError) as exc:   # the assistant being down or answering badly must not break the page
        log.warning("suggest-work-packages model unavailable (%s): %s", exc.__class__.__name__, str(exc)[:240])
        return {"suggestions": [],
                "reply": "The assistant did not respond, so no work packages were suggested. Try again.",
                "model": llm.name}
    await meter.record(pool, pid, user, "suggest-work-packages")
    suggestions = clean_suggestions(result.get("suggestions"), existing_titles)
    reply = result.get("reply") if isinstance(result.get("reply"), str) else ""
    if not suggestions and not reply:
        reply = "No additional work packages were suggested for this project."
    return {"suggestions": suggestions, "reply": reply[:500], "model": llm.name}
