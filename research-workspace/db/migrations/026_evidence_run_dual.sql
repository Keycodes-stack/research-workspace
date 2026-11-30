-- Persist each research run's dual-model drafts, so the chat can show what each model
-- itself claimed (workstream: side-by-side drafts on the Evidence page).
-- NULL means the run produced no dual result: every run made before this change, and
-- runs that ended before the models were asked (no passages, similarity gate, waiting
-- for sources) or failed. The columns store exactly what run_dual returned:
-- model_a / model_b are the per-model _record dicts (model name, status, elapsed_ms,
-- surviving claims, notes, issues, raw replies), judge is {verdict, raw}, disagreement
-- is the cross-check summary (or NULL when the models agreed). Additive only.
ALTER TABLE evidence_runs ADD COLUMN model_a JSONB;
ALTER TABLE evidence_runs ADD COLUMN model_b JSONB;
ALTER TABLE evidence_runs ADD COLUMN judge JSONB;
ALTER TABLE evidence_runs ADD COLUMN disagreement JSONB;
