-- Auto pipeline: one server-side run that researches every work package in order and then
-- drafts the decision report. One row per run; the partial unique index is what makes a
-- second concurrent run for the same project impossible (the API answers 409).
-- Additive only.

CREATE TABLE IF NOT EXISTS project_pipelines (
    id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id         UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    status             TEXT NOT NULL DEFAULT 'running'
        CHECK (status IN ('running', 'complete', 'failed')),
    current_task_id    UUID REFERENCES tasks(id) ON DELETE SET NULL,
    started_by         UUID,
    started_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at        TIMESTAMPTZ,
    error              TEXT,
    decision_report_id UUID REFERENCES decision_reports(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_project_pipelines_project
    ON project_pipelines(project_id, started_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_project_pipelines_one_running
    ON project_pipelines(project_id) WHERE status = 'running';

-- Final judge document: written by the pipeline synthesis (judge model, or a
-- deterministic document when no model answers) onto the draft decision report.
-- Human approval stays the existing decision approve endpoint.
ALTER TABLE decision_reports ADD COLUMN IF NOT EXISTS final_document TEXT;
ALTER TABLE decision_reports ADD COLUMN IF NOT EXISTS final_document_model TEXT;
