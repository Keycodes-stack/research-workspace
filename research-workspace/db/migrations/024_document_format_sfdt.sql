-- Allow the Syncfusion editor's format ('sfdt') in work package documents.
--
-- The workspace editor saves format='sfdt', but migration 015's CHECK only
-- allowed ('plain', 'tiptap'), so every editor save was rejected by the
-- database even after the API accepted the document (before: 422 from the
-- validator; after the validator fix: a CHECK violation / 500 on write).
-- No SFDT document has ever been stored (all 41 rows are 'tiptap').
-- The canvas apply path also writes the document's own format, so it needs
-- this too for SFDT documents.
ALTER TABLE work_package_documents DROP CONSTRAINT IF EXISTS work_package_documents_format_check;
ALTER TABLE work_package_documents ADD CONSTRAINT work_package_documents_format_check CHECK (format IN ('plain', 'tiptap', 'sfdt'));
