-- Final document Word editor: edited SFDT copy per decision report version.
-- Editing an approved report creates a new draft row (edited_from points back);
-- the approved original is never overwritten.
ALTER TABLE decision_reports ADD COLUMN IF NOT EXISTS edited_sfdt TEXT;
ALTER TABLE decision_reports ADD COLUMN IF NOT EXISTS edited_version INTEGER NOT NULL DEFAULT 0;
ALTER TABLE decision_reports ADD COLUMN IF NOT EXISTS edited_at TIMESTAMPTZ;
ALTER TABLE decision_reports ADD COLUMN IF NOT EXISTS edited_by UUID;
ALTER TABLE decision_reports ADD COLUMN IF NOT EXISTS edited_from UUID REFERENCES decision_reports(id) ON DELETE SET NULL;
