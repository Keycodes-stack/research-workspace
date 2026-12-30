-- Advanced research: source categories/providers, finding detail fields, multi-query runs,
-- evidence monitoring signals, and decision reports. Additive only; existing rows keep working.

ALTER TYPE source_origin ADD VALUE IF NOT EXISTS 'semantic_scholar';
ALTER TYPE source_origin ADD VALUE IF NOT EXISTS 'crossref';

ALTER TABLE sources ADD COLUMN IF NOT EXISTS category TEXT NOT NULL DEFAULT 'academic'
    CHECK (category IN ('academic', 'standards', 'industry', 'manufacturer', 'commercial'));
ALTER TABLE sources ADD COLUMN IF NOT EXISTS provider TEXT;
CREATE INDEX IF NOT EXISTS idx_sources_project_category ON sources(project_id, category);

ALTER TABLE evidence_items ADD COLUMN IF NOT EXISTS technology TEXT;
ALTER TABLE evidence_items ADD COLUMN IF NOT EXISTS operating_conditions TEXT;
ALTER TABLE evidence_items ADD COLUMN IF NOT EXISTS limitations TEXT;
ALTER TABLE evidence_items ADD COLUMN IF NOT EXISTS relevance_note TEXT;
ALTER TABLE evidence_items ADD COLUMN IF NOT EXISTS impact TEXT;
ALTER TABLE evidence_items ADD COLUMN IF NOT EXISTS confidence TEXT
    CHECK (confidence IS NULL OR confidence IN ('high', 'medium', 'low'));

ALTER TABLE evidence_runs ADD COLUMN IF NOT EXISTS queries JSONB NOT NULL DEFAULT '[]'::jsonb;

CREATE TABLE IF NOT EXISTS project_monitoring (
    project_id     UUID PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
    enabled        BOOLEAN NOT NULL DEFAULT true,
    interval_hours INT NOT NULL DEFAULT 24 CHECK (interval_hours BETWEEN 1 AND 720),
    last_checked_at TIMESTAMPTZ,
    next_check_at   TIMESTAMPTZ,
    last_result     TEXT,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Monitoring signals: new/updated evidence found by a re-search. A signal is a review flag only;
-- it never changes findings or a decision by itself.
CREATE TABLE IF NOT EXISTS evidence_signals (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id       UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    kind             TEXT NOT NULL DEFAULT 'new_source'
        CHECK (kind IN ('new_source', 'updated_source')),
    title            TEXT NOT NULL,
    detail           TEXT,
    source_doi       TEXT,
    source_url       TEXT,
    category         TEXT CHECK (category IS NULL OR category IN
        ('academic', 'standards', 'industry', 'manufacturer', 'commercial')),
    affected_item_ids UUID[] NOT NULL DEFAULT '{}',
    status           TEXT NOT NULL DEFAULT 'unread'
        CHECK (status IN ('unread', 'read', 'dismissed')),
    dedupe_key       TEXT NOT NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (project_id, dedupe_key)
);
CREATE INDEX IF NOT EXISTS idx_evidence_signals_project ON evidence_signals(project_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS decision_reports (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id     UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    recommendation TEXT NOT NULL CHECK (recommendation IN ('go', 'conditional_go', 'no_go')),
    summary        TEXT NOT NULL DEFAULT '',
    risks          JSONB NOT NULL DEFAULT '[]'::jsonb,
    evidence_ids   UUID[] NOT NULL DEFAULT '{}',
    status         TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'approved')),
    approved_by    UUID,
    approved_at    TIMESTAMPTZ,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_decision_reports_project ON decision_reports(project_id, created_at DESC);
