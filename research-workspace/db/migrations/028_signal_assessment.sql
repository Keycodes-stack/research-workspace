-- Signals radar: model assessment, search angle, provider and strength on each signal.
-- Additive only; older signals keep NULL assessment and render without it.

ALTER TABLE evidence_signals ADD COLUMN IF NOT EXISTS assessment JSONB;
ALTER TABLE evidence_signals ADD COLUMN IF NOT EXISTS angle TEXT
    CHECK (angle IS NULL OR angle IN
        ('core', 'technical', 'standards', 'manufacturing', 'commercial', 'risk', 'industry'));
ALTER TABLE evidence_signals ADD COLUMN IF NOT EXISTS provider TEXT;
ALTER TABLE evidence_signals ADD COLUMN IF NOT EXISTS strength REAL
    CHECK (strength IS NULL OR (strength >= 0 AND strength <= 1));
ALTER TABLE evidence_signals ADD COLUMN IF NOT EXISTS assessed_at TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS idx_evidence_signals_category
    ON evidence_signals(project_id, category, created_at DESC);
