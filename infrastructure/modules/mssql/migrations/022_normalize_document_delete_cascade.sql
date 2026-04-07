-- Migration 022: Normalize ON DELETE CASCADE for document-derived tables
--
-- Problem:
--   Several direct children of document_metadata use NO_ACTION on delete,
--   while others already use CASCADE. This causes inconsistent behavior:
--   deleting a document can fail due to FK violations.
--
-- Scope:
--   Enforce ON DELETE CASCADE for all active per-document output/state tables
--   that directly reference document_metadata(row_key):
--     - document_system_state
--     - extraction_outputs
--     - field_extraction_outputs
--     - indexing_outputs
--     - chunking_runs
--     - embedding_runs
--     - anonymisation_runs
--
-- Notes:
--   - Existing CASCADE constraints are left unchanged.
--   - If a NO_ACTION FK exists, it is dropped and recreated with CASCADE.
--   - Constraint names are normalized to the current migration naming.

PRINT '=== Migration 022: normalize ON DELETE CASCADE for document children ===';
GO

DECLARE @targets TABLE (
    table_name SYSNAME NOT NULL,
    desired_fk SYSNAME NOT NULL
);

INSERT INTO @targets (table_name, desired_fk)
VALUES
    ('document_system_state',   'FK_dss_document_metadata'),
    ('extraction_outputs',      'FK_extraction_outputs_metadata'),
    ('field_extraction_outputs','FK_field_extraction_outputs_metadata'),
    ('indexing_outputs',        'FK_indexing_outputs_metadata'),
    ('chunking_runs',           'FK_chunking_runs_metadata'),
    ('embedding_runs',          'FK_embedding_runs_metadata'),
    ('anonymisation_runs',      'FK_anonymisation_runs_metadata');

DECLARE @table_name SYSNAME;
DECLARE @desired_fk SYSNAME;
DECLARE @existing_fk SYSNAME;
DECLARE @delete_action INT;
DECLARE @sql NVARCHAR(MAX);

WHILE EXISTS (SELECT 1 FROM @targets)
BEGIN
    SELECT TOP 1
        @table_name = table_name,
        @desired_fk = desired_fk
    FROM @targets
    ORDER BY table_name;

    IF OBJECT_ID(N'dbo.' + @table_name, N'U') IS NULL
    BEGIN
        PRINT 'Skipping dbo.' + @table_name + ' (table does not exist)';
    END
    ELSE
    BEGIN
        SET @existing_fk = NULL;
        SET @delete_action = NULL;

        SELECT TOP 1
            @existing_fk = fk.name,
            @delete_action = fk.delete_referential_action
        FROM sys.foreign_keys fk
        JOIN sys.foreign_key_columns fkc
          ON fkc.constraint_object_id = fk.object_id
        WHERE fk.parent_object_id = OBJECT_ID(N'dbo.' + @table_name)
          AND fkc.parent_column_id = COLUMNPROPERTY(OBJECT_ID(N'dbo.' + @table_name), 'row_key', 'ColumnId')
          AND fk.referenced_object_id = OBJECT_ID(N'dbo.document_metadata')
          AND fkc.referenced_column_id = COLUMNPROPERTY(OBJECT_ID(N'dbo.document_metadata'), 'row_key', 'ColumnId');

        IF @existing_fk IS NOT NULL AND @delete_action = 1
        BEGIN
            PRINT 'OK dbo.' + @table_name + ' already has ON DELETE CASCADE (' + @existing_fk + ')';
        END
        ELSE
        BEGIN
            IF @existing_fk IS NOT NULL
            BEGIN
                SET @sql = N'ALTER TABLE dbo.' + QUOTENAME(@table_name) +
                           N' DROP CONSTRAINT ' + QUOTENAME(@existing_fk) + N';';
                EXEC sp_executesql @sql;
                PRINT 'Dropped FK ' + @existing_fk + ' on dbo.' + @table_name;
            END

            IF EXISTS (
                SELECT 1 FROM sys.foreign_keys
                WHERE parent_object_id = OBJECT_ID(N'dbo.' + @table_name)
                  AND name = @desired_fk
            )
            BEGIN
                SET @sql = N'ALTER TABLE dbo.' + QUOTENAME(@table_name) +
                           N' DROP CONSTRAINT ' + QUOTENAME(@desired_fk) + N';';
                EXEC sp_executesql @sql;
            END

            SET @sql = N'ALTER TABLE dbo.' + QUOTENAME(@table_name) +
                       N' WITH CHECK ADD CONSTRAINT ' + QUOTENAME(@desired_fk) +
                       N' FOREIGN KEY (row_key) REFERENCES dbo.document_metadata(row_key) ON DELETE CASCADE;';
            EXEC sp_executesql @sql;

            SET @sql = N'ALTER TABLE dbo.' + QUOTENAME(@table_name) +
                       N' CHECK CONSTRAINT ' + QUOTENAME(@desired_fk) + N';';
            EXEC sp_executesql @sql;

            PRINT 'Set ON DELETE CASCADE on dbo.' + @table_name + ' (' + @desired_fk + ')';
        END
    END

    DELETE FROM @targets WHERE table_name = @table_name;
END
GO

PRINT '=== Verification: document_metadata child FKs ===';
SELECT
    fk.name AS fk_name,
    OBJECT_SCHEMA_NAME(fk.parent_object_id) + '.' + OBJECT_NAME(fk.parent_object_id) AS child_table,
    fk.delete_referential_action_desc AS on_delete,
    fk.is_disabled,
    fk.is_not_trusted
FROM sys.foreign_keys fk
WHERE fk.referenced_object_id = OBJECT_ID('dbo.document_metadata')
  AND OBJECT_NAME(fk.parent_object_id) IN (
      'document_system_state',
      'document_step_state',
      'extraction_outputs',
      'field_extraction_outputs',
      'indexing_outputs',
      'chunking_runs',
      'chunking_outputs',
      'embedding_runs',
      'embedding_outputs',
      'anonymisation_runs',
      'anonymisation_outputs'
  )
ORDER BY child_table, fk_name;
GO

PRINT '=== Migration 022 complete ===';
GO
