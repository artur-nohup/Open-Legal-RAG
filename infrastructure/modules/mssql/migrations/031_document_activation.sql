/*
 * Migration 031 — Document Activation Gate
 *
 * Adds an is_active column to document_metadata, renames the table to
 * document_metadata_all, and creates a view named document_metadata that
 * filters to active rows only. All existing consumers (stored procs, index
 * manager, pipeline workers) transparently get only active rows through the
 * view. The sync daemon is updated separately to write to the base table.
 *
 * After running this migration, bulk-deactivate old documents:
 *
 *   WHILE 1 = 1
 *   BEGIN
 *       UPDATE TOP (50000) document_metadata_all
 *       SET is_active = 0
 *       WHERE is_active = 1
 *         AND modify_date < DATEADD(YEAR, -2, SYSDATETIMEOFFSET());
 *       IF @@ROWCOUNT = 0 BREAK;
 *   END
 *
 * IMPORTANT for future DDL:
 *   - ALTER TABLE must target document_metadata_all (the base table)
 *   - After adding/removing columns, run: EXEC sp_refreshview 'document_metadata'
 */

-- Step 1: Add is_active column (default 1 = active)
IF NOT EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata')
      AND name = 'is_active'
)
BEGIN
    ALTER TABLE document_metadata ADD is_active BIT NOT NULL DEFAULT 1;
    PRINT 'Added is_active column to document_metadata';
END
GO

-- Step 2: Create filtered index for efficient active-only queries
IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('document_metadata')
      AND name = 'idx_dm_active'
)
AND OBJECT_ID('document_metadata', 'U') IS NOT NULL
BEGIN
    CREATE NONCLUSTERED INDEX idx_dm_active
    ON document_metadata (is_active, modify_date)
    INCLUDE (row_key, filename, extension, dossier_id, dossier_name, file_size, blob_url)
    WHERE is_active = 1;
    PRINT 'Created idx_dm_active filtered index';
END
GO

-- Step 3: Rename the table to document_metadata_all
-- Only rename if document_metadata is still a table (not yet renamed)
IF OBJECT_ID('document_metadata', 'U') IS NOT NULL
   AND OBJECT_ID('document_metadata_all', 'U') IS NULL
BEGIN
    EXEC sp_rename 'document_metadata', 'document_metadata_all';
    PRINT 'Renamed document_metadata -> document_metadata_all';
END
GO

-- Step 4: Create the view with the original name
IF OBJECT_ID('document_metadata', 'V') IS NULL
   AND OBJECT_ID('document_metadata_all', 'U') IS NOT NULL
BEGIN
    EXEC('
        CREATE VIEW document_metadata AS
        SELECT * FROM document_metadata_all WHERE is_active = 1
    ');
    PRINT 'Created document_metadata view (active rows only)';
END
GO

-- Step 5: Grant SELECT on the view to rule_validator
-- The old grant followed the table rename, so rule_validator already has access
-- to document_metadata_all. Add explicit grant on the view for clarity.
IF OBJECT_ID('document_metadata', 'V') IS NOT NULL
BEGIN
    GRANT SELECT ON document_metadata TO rule_validator;
    PRINT 'Granted SELECT on document_metadata view to rule_validator';
END
GO
