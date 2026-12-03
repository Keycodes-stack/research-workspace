"""File a follow-up Ask claim as an evidence item, so a canvas-approved finding can arrive in the
document with its evidence hyperlink.

A ``[cite: <chunk-id>]`` marker in a follow-up answer cites a CHUNK id, not an evidence-item id, and
follow-up claims are never filed as evidence_items by the run path — so a canvas-approved finding's
citation usually has no evidence_items row. This module files exactly one row for the claim, then the
canvas SFDT apply path writes the finding as a proper SFDT hyperlink field pointing at that row
(the same field shape the editor writes on doc open; see ``build_sfdt_finding_paragraph``).

Standalone use (backfill worker): import this module with no FastAPI/router imports and call
``file_claim`` with an asyncpg pool or connection plus the task id, the claim text and the chunk id.
It never invents source links or claim text: the claim comes from the caller, the source identity
comes from the chunk's own source row. When the chunk cannot be resolved — or the task has no
evidence run to attach the row to — it returns None: no item, no fake link.

Schema facts this relies on (migrations 001/021/022/026):

* ``evidence_items`` columns: id, run_id (NOT NULL, FK evidence_runs), task_id, project_id, seq,
  claim_text, quote, status ('verified'/'pending'), found_by TEXT[], confirmed, chunk_ids UUID[],
  source_id, source_title, doi, source_url, origin, pub_year, accessed_on, created_at. It has NO
  model_a / model_b / judge / disagreement columns — those live on evidence_runs (026), so there is
  nothing to NULL here. A filed follow-up claim has no dual-model run, so it is stored as status
  'pending', confirmed False, found_by [] — the same honest shape as the run's unverified-passage
  fallback items (``evidence.fallback_items``).
* Chunk to source: ``chunks.source_id -> sources.id``; the source row supplies title, doi,
  source_url, origin and year. ``sources`` has a ``year`` column (001).
* ``task_sources`` is NOT written here. P-059's project mode is open_discovery, which does not gate
  on task_sources (the Ask path reads the project's uploads and papers; only closed_repository reads
  task_sources alone). In closed mode an added row would also break the approval lock: Ask 409s
  unless ``compute_lock_hash(task_sources)`` still equals the sealed ``source_lock_hash``.
"""
import re
from contextlib import asynccontextmanager, nullcontext
from datetime import datetime, timezone
from uuid import UUID

# The citation marker a follow-up answer appends to a claim: "- <claim> [cite: <chunk-uuid>]"
# (routes_tasks renders answers that way). Only a full UUID is accepted — a short prefix cannot be
# resolved to a chunk without guessing.
CITE_RE = re.compile(
    r"\[cite:\s*([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\]")
_BULLET_RE = re.compile(r"^(?:[\u2022\u00b7\-\u2013\u2014*]\s+)+")

# The hyperlink field the editor writes (DocEditor applyFindingLinks, insertHyperlinkInternal with
# isBookmark=true): field begin / field code / separator / display / field end. Copied verbatim from
# the ALEM bullet in the P-059 SFDT backup (p059-sfdt-backup-2026-12-03.json, block 13) — the
# fieldType values, the " HYPERLINK ..." code text with its leading/trailing space, and the
# characterFormat values are the editor's own. The editor bullet also carries a trailing " [n]"
# source-number inline; that number is assigned by _findings_lines order at run time and cannot be
# derived for a single appended finding, so it is NOT written here — the link target
# (evidence-<item-id>) is what matters, and the editor re-links the same text on open either way.
_FIELD_CF = {"underline": "None", "fontColor": "#00000000"}
_DISPLAY_CF = {"underline": "Single", "fontColor": "#0563c1"}


def clean_claim_text(text: str) -> str:
    """The claim as document prose: ``[cite: ...]`` markers removed (the hyperlink now carries the
    citation) and one leading bullet/list marker removed (the paragraph builder adds its own "• ",
    so a claim that already starts with one would render "• •", as the two plain-text P-059 bullets
    do today). Everything else is kept verbatim — no rewording, no invented text."""
    out = CITE_RE.sub("", text or "")
    out = " ".join(out.split())
    out = _BULLET_RE.sub("", out).strip()
    return " ".join(out.split())


def extract_cite_id(text: str):
    """The first ``[cite: <chunk-uuid>]`` marker in the text, as a UUID, or None when there is none."""
    m = CITE_RE.search(text or "")
    if m is None:
        return None
    try:
        return UUID(m.group(1))
    except ValueError:
        return None


def build_sfdt_finding_paragraph(text: str, item_id) -> dict:
    """One SFDT paragraph block for a filed finding: a bullet whose text is a proper hyperlink field
    to ``evidence-<item_id>``. The inline sequence replicates the editor's ALEM bullet exactly (see
    the module docstring): bullet prefix / field begin (fieldType 0, hasFieldEnd) / field-code inline
    / separator (fieldType 2) / display inline (the finding text, Single underline, #0563c1) / field
    end (fieldType 1). The export path (word_export.sfdt_paragraphs) skips the field-code inline, so
    the code never leaks into the .docx export or the model prompt; the display text is the text."""
    display = clean_claim_text(text)
    field_code = f' HYPERLINK \\l "evidence-{item_id}" \\o "View evidence" '
    return {
        "paragraphFormat": {
            "borders": {"top": {}, "left": {}, "right": {}, "bottom": {},
                        "horizontal": {}, "vertical": {}},
            "styleName": "Normal",
            "listFormat": {},
        },
        "characterFormat": {},
        "inlines": [
            {"characterFormat": {}, "text": "\u2022 "},
            {"characterFormat": dict(_FIELD_CF), "fieldType": 0, "hasFieldEnd": True},
            {"characterFormat": dict(_FIELD_CF), "text": field_code},
            {"characterFormat": dict(_FIELD_CF), "fieldType": 2},
            {"characterFormat": dict(_DISPLAY_CF), "text": display},
            {"characterFormat": dict(_FIELD_CF), "fieldType": 1},
        ],
    }


@asynccontextmanager
async def _session(db):
    """A connection from a pool, or the connection itself when one is passed directly."""
    if hasattr(db, "acquire"):
        async with db.acquire() as conn:
            yield conn
    else:
        yield db


def _transaction(conn):
    """The connection's transaction when it has one (asyncpg does; a test fake provides its own)."""
    return conn.transaction() if hasattr(conn, "transaction") else nullcontext()


async def file_claim(db, task_id, claim_text: str, chunk_id):
    """File one follow-up claim as an evidence item for a task. Returns the item id (UUID), or None
    when nothing was filed: no claim text left after cleaning, an unparseable chunk id, an unknown
    task, a task with no evidence run to attach the row to, or a chunk that resolves to no source.

    Dedupe first, inside one transaction: when an item for this task already covers this chunk
    (``$chunk = ANY(chunk_ids)``) or carries this exact claim text, its id is returned and no
    duplicate row is created — so re-running a backfill, or retrying a canvas apply after the
    document update raced, is safe. The new row continues the project's ``seq`` sequence
    (``Evidence NNN``) and is filed as 'pending' / unconfirmed: a follow-up claim has no dual-model
    run behind it, so it must never present as verified."""
    text = clean_claim_text(claim_text)
    if not text:
        return None
    try:
        chunk_uuid = chunk_id if isinstance(chunk_id, UUID) else UUID(str(chunk_id))
    except (ValueError, AttributeError, TypeError):
        return None
    try:
        task_uuid = task_id if isinstance(task_id, UUID) else UUID(str(task_id))
    except (ValueError, AttributeError, TypeError):
        return None

    async with _session(db) as conn:
        async with _transaction(conn):
            task = await conn.fetchrow(
                "SELECT project_id FROM tasks WHERE id=$1", task_uuid)
            if task is None:
                return None
            run = await conn.fetchrow(
                "SELECT id FROM evidence_runs WHERE task_id=$1", task_uuid)
            if run is None:
                # run_id is NOT NULL on evidence_items: there is no honest row to attach to, and
                # inventing a run row would misrepresent a run that never happened.
                return None
            chunk = await conn.fetchrow(
                """SELECT c.id AS chunk_id, c.source_id, s.title, s.doi, s.source_url,
                          s.origin, s.year
                   FROM chunks c JOIN sources s ON s.id = c.source_id WHERE c.id=$1""",
                chunk_uuid)
            if chunk is None:
                return None
            existing = await conn.fetchrow(
                """SELECT id FROM evidence_items
                   WHERE task_id=$1 AND ($2 = ANY(chunk_ids) OR claim_text=$3)
                   ORDER BY created_at ASC LIMIT 1""",
                task_uuid, chunk_uuid, text)
            if existing is not None:
                return existing["id"]
            seq = await conn.fetchval(
                "SELECT COALESCE(MAX(seq), 0) FROM evidence_items WHERE project_id=$1",
                task["project_id"])
            source_url = (f"https://doi.org/{chunk['doi']}" if chunk["doi"]
                          else chunk["source_url"])
            return await conn.fetchval(
                """INSERT INTO evidence_items (run_id, task_id, project_id, seq, claim_text, quote,
                       status, found_by, confirmed, chunk_ids, source_id, source_title, doi,
                       source_url, origin, pub_year, accessed_on)
                   VALUES ($1,$2,$3,$4,$5,'','pending','{}',false,$6,$7,$8,$9,$10,$11,$12,$13)
                   RETURNING id""",
                run["id"], task_uuid, task["project_id"], (seq or 0) + 1, text, [chunk_uuid],
                chunk["source_id"], chunk["title"], chunk["doi"], source_url,
                str(chunk["origin"]) if chunk["origin"] is not None else None,
                chunk["year"], datetime.now(timezone.utc).date())
