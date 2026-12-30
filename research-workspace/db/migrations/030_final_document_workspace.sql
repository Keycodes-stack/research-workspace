-- Final document workspace: chat thread about the final judge document.
-- One thread per project; each message records which document version it was
-- asked against, so old approved versions keep their context.
CREATE TABLE IF NOT EXISTS final_document_messages (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id  UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    report_id   UUID REFERENCES decision_reports(id) ON DELETE SET NULL,
    role        TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content     TEXT NOT NULL,
    citations   JSONB NOT NULL DEFAULT '[]'::jsonb,
    model       TEXT,
    created_by  UUID,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_final_document_messages_project
    ON final_document_messages(project_id, created_at);
