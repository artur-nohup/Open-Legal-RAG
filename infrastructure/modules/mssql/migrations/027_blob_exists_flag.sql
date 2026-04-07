-- Migration 027: Add blob_exists flag to document_system_state
--
-- Tracks whether the source blob in Azure Blob Storage actually exists.
-- Values: NULL = unknown (not yet checked), 1 = confirmed exists, 0 = confirmed missing.
--
-- Set lazily by the extraction worker:
--   - save_extraction() sets blob_exists = 1 (successful download proves existence)
--   - ResourceNotFoundError sets blob_exists = 0
--
-- Can also be bulk-populated via applications/scripts/check_blob_exists.py
--
-- Run: sqlcmd -S REDACTED.database.windows.net -d datamanager \
--             -U REDACTED -P '...' -i 027_blob_exists_flag.sql

PRINT '=== Migration 027: Add blob_exists flag to document_system_state ===';
GO

-- 1. Add the column (nullable BIT, NULL = unknown)
IF NOT EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_system_state')
      AND name = 'blob_exists'
)
BEGIN
    ALTER TABLE document_system_state ADD blob_exists BIT NULL;
    PRINT 'Added column blob_exists to document_system_state';
END
ELSE
BEGIN
    PRINT 'Column blob_exists already exists — skipping';
END
GO

-- 2. Filtered index: only indexes confirmed-missing blobs (blob_exists = 0).
--    Near-zero storage overhead since most blobs exist.
IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('document_system_state')
      AND name = 'idx_dss_blob_exists'
)
BEGIN
    CREATE NONCLUSTERED INDEX idx_dss_blob_exists
        ON document_system_state (blob_exists)
        WHERE blob_exists = 0;
    PRINT 'Created filtered index idx_dss_blob_exists (WHERE blob_exists = 0)';
END
ELSE
BEGIN
    PRINT 'Index idx_dss_blob_exists already exists — skipping';
END
GO

PRINT '=== Migration 027 complete ===';
GO
