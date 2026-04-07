-- 013_schema_cleanup.sql
-- Schema cleanup: extract index_status to document_system_state table,
-- drop obsolete columns (document_class, category), convert string
-- columns to proper types (create_date, modify_date, file_size,
-- timestamp, uploaded_at), and update the sync trigger.
--
-- Author: Artur Renzenbrink
-- Date:   2026-02-24
--
-- Run: sqlcmd -S <server>.database.windows.net -d datamanager -U REDACTED -P "<password>" -i 013_schema_cleanup.sql
--
-- NOTE: document_metadata has ~727k rows. Column type conversions use
--       TRY_PARSE / TRY_CAST so invalid values become NULL rather than
--       causing failures.

-- ============================================================================
-- Step 1: Create document_system_state table
-- ============================================================================
IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = 'document_system_state')
BEGIN
    CREATE TABLE document_system_state (
        row_key        NVARCHAR(100) NOT NULL PRIMARY KEY,
        index_status   NVARCHAR(40)  NOT NULL DEFAULT 'pending',
        first_seen_at  DATETIMEOFFSET NOT NULL DEFAULT SYSDATETIMEOFFSET(),
        last_synced_at DATETIMEOFFSET NOT NULL DEFAULT SYSDATETIMEOFFSET(),
        CONSTRAINT FK_dss_document_metadata
            FOREIGN KEY (row_key) REFERENCES document_metadata(row_key)
    );
    PRINT 'Created table document_system_state';
END
ELSE
    PRINT 'Table document_system_state already exists';
GO

-- Index on index_status for filtering queries
IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('document_system_state') AND name = 'idx_dss_index_status'
)
BEGIN
    CREATE INDEX idx_dss_index_status
        ON document_system_state (index_status);
    PRINT 'Created index idx_dss_index_status';
END
ELSE
    PRINT 'Index idx_dss_index_status already exists';
GO

-- Populate from document_metadata (only rows not yet migrated)
IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'index_status'
)
BEGIN
    INSERT INTO document_system_state (row_key, index_status)
    SELECT dm.row_key, dm.index_status
    FROM document_metadata dm
    WHERE NOT EXISTS (
        SELECT 1 FROM document_system_state dss WHERE dss.row_key = dm.row_key
    );
    PRINT 'Populated document_system_state from document_metadata';
END
ELSE
    PRINT 'Column index_status already removed from document_metadata -- skipping population';
GO

-- ============================================================================
-- Step 2: Drop index_status from document_metadata
-- ============================================================================
IF EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'idx_document_metadata_index_status'
)
BEGIN
    DROP INDEX idx_document_metadata_index_status ON document_metadata;
    PRINT 'Dropped index idx_document_metadata_index_status';
END
ELSE
    PRINT 'Index idx_document_metadata_index_status does not exist';
GO

-- Drop default constraint before dropping the column
IF EXISTS (
    SELECT 1 FROM sys.default_constraints
    WHERE name = 'DF_document_metadata_index_status'
)
BEGIN
    ALTER TABLE document_metadata DROP CONSTRAINT DF_document_metadata_index_status;
    PRINT 'Dropped default constraint DF_document_metadata_index_status';
END
GO

IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'index_status'
)
BEGIN
    -- Drop any remaining unnamed default constraints on index_status
    DECLARE @dc_name NVARCHAR(256);
    SELECT @dc_name = dc.name
    FROM sys.default_constraints dc
    JOIN sys.columns c ON dc.parent_object_id = c.object_id AND dc.parent_column_id = c.column_id
    WHERE dc.parent_object_id = OBJECT_ID('document_metadata') AND c.name = 'index_status';

    IF @dc_name IS NOT NULL
    BEGIN
        EXEC('ALTER TABLE document_metadata DROP CONSTRAINT ' + @dc_name);
        PRINT 'Dropped unnamed default constraint on index_status';
    END

    ALTER TABLE document_metadata DROP COLUMN index_status;
    PRINT 'Dropped column index_status from document_metadata';
END
ELSE
    PRINT 'Column index_status already dropped from document_metadata';
GO

-- ============================================================================
-- Step 3: Drop document_class column
-- ============================================================================
IF EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'idx_dm_document_class'
)
BEGIN
    DROP INDEX idx_dm_document_class ON document_metadata;
    PRINT 'Dropped index idx_dm_document_class';
END
ELSE
    PRINT 'Index idx_dm_document_class does not exist';
GO

IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'document_class'
)
BEGIN
    ALTER TABLE document_metadata DROP COLUMN document_class;
    PRINT 'Dropped column document_class from document_metadata';
END
ELSE
    PRINT 'Column document_class already dropped from document_metadata';
GO

-- ============================================================================
-- Step 4: Drop category column
-- ============================================================================
IF EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'idx_dm_category'
)
BEGIN
    DROP INDEX idx_dm_category ON document_metadata;
    PRINT 'Dropped index idx_dm_category';
END
ELSE
    PRINT 'Index idx_dm_category does not exist';
GO

IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'category'
)
BEGIN
    ALTER TABLE document_metadata DROP COLUMN category;
    PRINT 'Dropped column category from document_metadata';
END
ELSE
    PRINT 'Column category already dropped from document_metadata';
GO

-- ============================================================================
-- Step 5: Delete search_field_registry entries for dropped columns
-- ============================================================================
DELETE FROM search_field_registry WHERE field_name IN ('document_class', 'category');
PRINT 'Deleted search_field_registry entries for document_class and category';
GO

-- ============================================================================
-- Step 6: Convert create_date from NVARCHAR(200) to DATETIMEOFFSET
-- ============================================================================
IF NOT EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'create_date_new'
)
AND EXISTS (
    SELECT 1 FROM sys.columns c
    JOIN sys.types t ON c.user_type_id = t.user_type_id
    WHERE c.object_id = OBJECT_ID('document_metadata') AND c.name = 'create_date' AND t.name = 'nvarchar'
)
BEGIN
    ALTER TABLE document_metadata ADD create_date_new DATETIMEOFFSET NULL;
    PRINT 'Added column create_date_new (DATETIMEOFFSET)';
END
ELSE
    PRINT 'Column create_date_new already exists or create_date already converted';
GO

IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'create_date_new'
)
BEGIN
    UPDATE document_metadata
    SET create_date_new = TRY_PARSE(create_date AS DATETIMEOFFSET USING 'de-DE');
    PRINT 'Populated create_date_new via TRY_PARSE (de-DE format)';
END
GO

IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'create_date_new'
)
AND EXISTS (
    SELECT 1 FROM sys.columns c
    JOIN sys.types t ON c.user_type_id = t.user_type_id
    WHERE c.object_id = OBJECT_ID('document_metadata') AND c.name = 'create_date' AND t.name = 'nvarchar'
)
BEGIN
    ALTER TABLE document_metadata DROP COLUMN create_date;
    PRINT 'Dropped old create_date (NVARCHAR) column';
END
GO

IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'create_date_new'
)
BEGIN
    EXEC sp_rename 'document_metadata.create_date_new', 'create_date', 'COLUMN';
    PRINT 'Renamed create_date_new to create_date';
END
GO

-- ============================================================================
-- Step 7: Convert modify_date from NVARCHAR(200) to DATETIMEOFFSET
-- ============================================================================
IF NOT EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'modify_date_new'
)
AND EXISTS (
    SELECT 1 FROM sys.columns c
    JOIN sys.types t ON c.user_type_id = t.user_type_id
    WHERE c.object_id = OBJECT_ID('document_metadata') AND c.name = 'modify_date' AND t.name = 'nvarchar'
)
BEGIN
    ALTER TABLE document_metadata ADD modify_date_new DATETIMEOFFSET NULL;
    PRINT 'Added column modify_date_new (DATETIMEOFFSET)';
END
ELSE
    PRINT 'Column modify_date_new already exists or modify_date already converted';
GO

IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'modify_date_new'
)
BEGIN
    UPDATE document_metadata
    SET modify_date_new = TRY_PARSE(modify_date AS DATETIMEOFFSET USING 'de-DE');
    PRINT 'Populated modify_date_new via TRY_PARSE (de-DE format)';
END
GO

IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'modify_date_new'
)
AND EXISTS (
    SELECT 1 FROM sys.columns c
    JOIN sys.types t ON c.user_type_id = t.user_type_id
    WHERE c.object_id = OBJECT_ID('document_metadata') AND c.name = 'modify_date' AND t.name = 'nvarchar'
)
BEGIN
    ALTER TABLE document_metadata DROP COLUMN modify_date;
    PRINT 'Dropped old modify_date (NVARCHAR) column';
END
GO

IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'modify_date_new'
)
BEGIN
    EXEC sp_rename 'document_metadata.modify_date_new', 'modify_date', 'COLUMN';
    PRINT 'Renamed modify_date_new to modify_date';
END
GO

-- ============================================================================
-- Step 8: Convert file_size from NVARCHAR(200) to BIGINT
-- ============================================================================
IF NOT EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'file_size_new'
)
AND EXISTS (
    SELECT 1 FROM sys.columns c
    JOIN sys.types t ON c.user_type_id = t.user_type_id
    WHERE c.object_id = OBJECT_ID('document_metadata') AND c.name = 'file_size' AND t.name = 'nvarchar'
)
BEGIN
    ALTER TABLE document_metadata ADD file_size_new BIGINT NULL;
    PRINT 'Added column file_size_new (BIGINT)';
END
ELSE
    PRINT 'Column file_size_new already exists or file_size already converted';
GO

IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'file_size_new'
)
BEGIN
    UPDATE document_metadata
    SET file_size_new = TRY_CAST(file_size AS BIGINT);
    PRINT 'Populated file_size_new via TRY_CAST';
END
GO

IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'file_size_new'
)
AND EXISTS (
    SELECT 1 FROM sys.columns c
    JOIN sys.types t ON c.user_type_id = t.user_type_id
    WHERE c.object_id = OBJECT_ID('document_metadata') AND c.name = 'file_size' AND t.name = 'nvarchar'
)
BEGIN
    ALTER TABLE document_metadata DROP COLUMN file_size;
    PRINT 'Dropped old file_size (NVARCHAR) column';
END
GO

IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'file_size_new'
)
BEGIN
    EXEC sp_rename 'document_metadata.file_size_new', 'file_size', 'COLUMN';
    PRINT 'Renamed file_size_new to file_size';
END
GO

-- ============================================================================
-- Step 9: Convert [timestamp] from NVARCHAR(200) to DATETIMEOFFSET
-- ============================================================================
IF NOT EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'timestamp_new'
)
AND EXISTS (
    SELECT 1 FROM sys.columns c
    JOIN sys.types t ON c.user_type_id = t.user_type_id
    WHERE c.object_id = OBJECT_ID('document_metadata') AND c.name = 'timestamp' AND t.name = 'nvarchar'
)
BEGIN
    ALTER TABLE document_metadata ADD timestamp_new DATETIMEOFFSET NULL;
    PRINT 'Added column timestamp_new (DATETIMEOFFSET)';
END
ELSE
    PRINT 'Column timestamp_new already exists or [timestamp] already converted';
GO

IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'timestamp_new'
)
BEGIN
    UPDATE document_metadata
    SET timestamp_new = TRY_CAST([timestamp] AS DATETIMEOFFSET);
    PRINT 'Populated timestamp_new via TRY_CAST';
END
GO

IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'timestamp_new'
)
AND EXISTS (
    SELECT 1 FROM sys.columns c
    JOIN sys.types t ON c.user_type_id = t.user_type_id
    WHERE c.object_id = OBJECT_ID('document_metadata') AND c.name = 'timestamp' AND t.name = 'nvarchar'
)
BEGIN
    ALTER TABLE document_metadata DROP COLUMN [timestamp];
    PRINT 'Dropped old [timestamp] (NVARCHAR) column';
END
GO

IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'timestamp_new'
)
BEGIN
    EXEC sp_rename 'document_metadata.timestamp_new', 'timestamp', 'COLUMN';
    PRINT 'Renamed timestamp_new to [timestamp]';
END
GO

-- ============================================================================
-- Step 10: Convert uploaded_at from NVARCHAR(200) to DATETIMEOFFSET
-- ============================================================================
IF NOT EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'uploaded_at_new'
)
AND EXISTS (
    SELECT 1 FROM sys.columns c
    JOIN sys.types t ON c.user_type_id = t.user_type_id
    WHERE c.object_id = OBJECT_ID('document_metadata') AND c.name = 'uploaded_at' AND t.name = 'nvarchar'
)
BEGIN
    ALTER TABLE document_metadata ADD uploaded_at_new DATETIMEOFFSET NULL;
    PRINT 'Added column uploaded_at_new (DATETIMEOFFSET)';
END
ELSE
    PRINT 'Column uploaded_at_new already exists or uploaded_at already converted';
GO

IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'uploaded_at_new'
)
BEGIN
    UPDATE document_metadata
    SET uploaded_at_new = TRY_CAST(uploaded_at AS DATETIMEOFFSET);
    PRINT 'Populated uploaded_at_new via TRY_CAST';
END
GO

IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'uploaded_at_new'
)
AND EXISTS (
    SELECT 1 FROM sys.columns c
    JOIN sys.types t ON c.user_type_id = t.user_type_id
    WHERE c.object_id = OBJECT_ID('document_metadata') AND c.name = 'uploaded_at' AND t.name = 'nvarchar'
)
BEGIN
    ALTER TABLE document_metadata DROP COLUMN uploaded_at;
    PRINT 'Dropped old uploaded_at (NVARCHAR) column';
END
GO

IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'uploaded_at_new'
)
BEGIN
    EXEC sp_rename 'document_metadata.uploaded_at_new', 'uploaded_at', 'COLUMN';
    PRINT 'Renamed uploaded_at_new to uploaded_at';
END
GO

-- ============================================================================
-- Step 11: Update search_field_registry field_type for date columns
-- ============================================================================
UPDATE search_field_registry
SET field_type = 'Edm.DateTimeOffset', updated_at = SYSDATETIMEOFFSET()
WHERE field_name IN ('create_date', 'modify_date');
PRINT 'Updated search_field_registry field_type for create_date and modify_date';
GO

-- ============================================================================
-- Step 12: Recreate trg_document_metadata_sync trigger
--          Removes references to dropped columns (index_status,
--          document_class, category) and uses DATETIMEOFFSET-safe
--          comparisons for create_date and modify_date.
-- ============================================================================
CREATE OR ALTER TRIGGER trg_document_metadata_sync
ON document_metadata
AFTER INSERT, UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;

    DECLARE @affected TABLE (row_key NVARCHAR(200), blob_url NVARCHAR(1000) NULL);

    -- Inserts
    INSERT INTO @affected (row_key)
    SELECT i.row_key
    FROM inserted i
    LEFT JOIN deleted d ON i.row_key = d.row_key
    WHERE d.row_key IS NULL;

    -- Updates: only sync-relevant columns (no index_status, document_class, category)
    INSERT INTO @affected (row_key)
    SELECT i.row_key
    FROM inserted i
    INNER JOIN deleted d ON i.row_key = d.row_key
    WHERE ISNULL(CAST(i.title AS NVARCHAR(MAX)), '') <> ISNULL(CAST(d.title AS NVARCHAR(MAX)), '')
       OR ISNULL(CAST(i.dossier_name AS NVARCHAR(MAX)), '') <> ISNULL(CAST(d.dossier_name AS NVARCHAR(MAX)), '')
       OR ISNULL(i.dossier_reference, '') <> ISNULL(d.dossier_reference, '')
       OR ISNULL(i.extension, '') <> ISNULL(d.extension, '')
       OR ISNULL(i.dossier_id, '') <> ISNULL(d.dossier_id, '')
       OR ISNULL(CAST(i.filename AS NVARCHAR(MAX)), '') <> ISNULL(CAST(d.filename AS NVARCHAR(MAX)), '')
       OR ISNULL(i.create_date, CAST('1900-01-01' AS DATETIMEOFFSET)) <> ISNULL(d.create_date, CAST('1900-01-01' AS DATETIMEOFFSET))
       OR ISNULL(i.modify_date, CAST('1900-01-01' AS DATETIMEOFFSET)) <> ISNULL(d.modify_date, CAST('1900-01-01' AS DATETIMEOFFSET));

    -- Deletes
    INSERT INTO @affected (row_key, blob_url)
    SELECT d.row_key, d.blob_url
    FROM deleted d
    LEFT JOIN inserted i ON d.row_key = i.row_key
    WHERE i.row_key IS NULL;

    IF NOT EXISTS (SELECT 1 FROM @affected)
        RETURN;

    INSERT INTO sync_queue (row_key, blob_url)
    SELECT row_key, blob_url FROM @affected;

    BEGIN TRY
        DECLARE @response NVARCHAR(MAX);
        DECLARE @url NVARCHAR(MAX) = N'https://REDACTED.azurewebsites.net/api/sync-notify';
        DECLARE @payload NVARCHAR(MAX) = N'{"source":"sql_trigger"}';

        EXEC sp_invoke_external_rest_endpoint
            @url = @url,
            @method = 'POST',
            @payload = @payload,
            @timeout = 2,
            @response = @response OUTPUT;
    END TRY
    BEGIN CATCH
        DECLARE @err_msg NVARCHAR(4000) = ERROR_MESSAGE();
    END CATCH;
END;
GO

PRINT 'Recreated trigger trg_document_metadata_sync (removed index_status, document_class, category references)';
GO

PRINT '=== Migration 013_schema_cleanup complete ===';
