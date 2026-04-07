-- Migration 003: Add doc_version_num for proper numeric ordering
--
-- doc_version is NVARCHAR, so string ordering is wrong ("9" > "20").
-- This adds a persisted INT column and rebuilds the index to use it.
-- Combined with NOT EXISTS (instead of ROW_NUMBER), this makes the
-- latest-version filter an O(matched_rows) index seek operation.
--
-- Run: sqlcmd -S REDACTED.database.windows.net -d datamanager \
--             -U REDACTED -P '...' -i 003_add_doc_version_num.sql

-- ── 1. Add persisted computed column for numeric version ──
IF NOT EXISTS (
  SELECT 1 FROM sys.columns
  WHERE object_id = OBJECT_ID('document_metadata') AND name = 'doc_version_num'
)
BEGIN
  ALTER TABLE document_metadata ADD doc_version_num AS TRY_CAST(doc_version AS INT) PERSISTED;
  PRINT 'Added doc_version_num computed column';
END
ELSE
  PRINT 'doc_version_num column already exists';
GO

-- ── 2. Rebuild index with numeric version for correct sort order ──
IF EXISTS (
  SELECT 1 FROM sys.indexes
  WHERE object_id = OBJECT_ID('document_metadata') AND name = 'idx_dm_doc_base_key_version'
)
BEGIN
  DROP INDEX idx_dm_doc_base_key_version ON document_metadata;
  PRINT 'Dropped old idx_dm_doc_base_key_version';
END
GO

CREATE INDEX idx_dm_doc_base_key_version
ON document_metadata (doc_base_key, doc_version_num DESC)
INCLUDE (row_key);
PRINT 'Created idx_dm_doc_base_key_version with numeric version';
GO

PRINT 'Migration 003 complete';
