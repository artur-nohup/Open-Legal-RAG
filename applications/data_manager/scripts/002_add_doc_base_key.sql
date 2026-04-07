-- Migration 002: Add doc_base_key computed column + index
--
-- Problem: content_id is unique per row (useless for grouping versions).
-- The actual document identity is encoded in row_key as {base}_v{N},
-- where {N} matches doc_version.
--
-- This adds a persisted computed column that strips the _v{N} suffix,
-- giving us the real document grouping key for the latest-version filter.
--
-- Also removes duplicate indexes created by both the migration script
-- and manual setup.
--
-- Run: sqlcmd -S REDACTED.database.windows.net -d datamanager \
--             -U REDACTED -P '...' -i 002_add_doc_base_key.sql

-- ── 1. Add persisted computed column ──
IF NOT EXISTS (
  SELECT 1 FROM sys.columns
  WHERE object_id = OBJECT_ID('document_metadata') AND name = 'doc_base_key'
)
BEGIN
  ALTER TABLE document_metadata ADD doc_base_key AS
    CASE
      WHEN doc_version IS NOT NULL
        AND LEN(doc_version) > 0
        AND row_key LIKE '%[_]v' + doc_version
      THEN LEFT(row_key, LEN(row_key) - LEN(doc_version) - 2)
      ELSE row_key
    END
  PERSISTED;
  PRINT 'Added doc_base_key computed column';
END
ELSE
  PRINT 'doc_base_key column already exists';
GO

-- ── 2. Index for latest-version filter (ROW_NUMBER PARTITION BY doc_base_key) ──
IF NOT EXISTS (
  SELECT 1 FROM sys.indexes
  WHERE object_id = OBJECT_ID('document_metadata') AND name = 'idx_dm_doc_base_key_version'
)
BEGIN
  CREATE INDEX idx_dm_doc_base_key_version
  ON document_metadata (doc_base_key, doc_version DESC)
  INCLUDE (row_key);
  PRINT 'Created idx_dm_doc_base_key_version';
END
GO

-- ── 3. Remove duplicate indexes ──
-- The migration script and manual setup both created indexes on the same columns.

IF EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID('document_metadata') AND name = 'idx_document_metadata_category')
  AND EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID('document_metadata') AND name = 'idx_dm_category')
BEGIN
  DROP INDEX idx_document_metadata_category ON document_metadata;
  PRINT 'Dropped duplicate idx_document_metadata_category';
END
GO

IF EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID('document_metadata') AND name = 'idx_document_metadata_document_class')
  AND EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID('document_metadata') AND name = 'idx_dm_document_class')
BEGIN
  DROP INDEX idx_document_metadata_document_class ON document_metadata;
  PRINT 'Dropped duplicate idx_document_metadata_document_class';
END
GO

IF EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID('document_metadata') AND name = 'idx_document_metadata_dossier_id')
  AND EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID('document_metadata') AND name = 'idx_dm_dossier_id')
BEGIN
  DROP INDEX idx_document_metadata_dossier_id ON document_metadata;
  PRINT 'Dropped duplicate idx_document_metadata_dossier_id';
END
GO

IF EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID('document_metadata') AND name = 'idx_document_metadata_filename')
  AND EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID('document_metadata') AND name = 'idx_dm_filename')
BEGIN
  DROP INDEX idx_document_metadata_filename ON document_metadata;
  PRINT 'Dropped duplicate idx_document_metadata_filename';
END
GO

IF EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID('document_metadata') AND name = 'idx_document_metadata_partition_key')
  AND EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID('document_metadata') AND name = 'idx_dm_partition_key')
BEGIN
  DROP INDEX idx_document_metadata_partition_key ON document_metadata;
  PRINT 'Dropped duplicate idx_document_metadata_partition_key';
END
GO

PRINT 'Migration 002 complete';
