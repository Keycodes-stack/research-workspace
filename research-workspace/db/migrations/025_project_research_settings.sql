-- Per-project research settings (workstream A): which sources a research run
-- may use, which Knowledge Library entries are active, which model panel
-- reasons, and how deep the reasoning goes. Stored as JSONB in its own column
-- (never in projects.meta, which holds the charter and insights only);
-- '{}' means all defaults (see app/research_settings.py).
ALTER TABLE projects ADD COLUMN research_settings JSONB NOT NULL DEFAULT '{}';
