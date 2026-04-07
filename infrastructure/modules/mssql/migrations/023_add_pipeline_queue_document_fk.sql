-- Migration 023: Add referential integrity for pipeline_queue.row_key
--
-- Problem:
--   pipeline_queue currently has no FK to document_metadata. If documents are
--   deleted while queue rows still exist, stale queue entries can accumulate.
--
-- Solution:
--   1. Remove orphan queue rows (defensive; required before FK add)
--   2. Add FK pipeline_queue(row_key) -> document_metadata(row_key)
--      with ON DELETE CASCADE
--   3. Add an index on row_key to support FK checks and parent deletes

PRINT '=== Migration 023: add FK on pipeline_queue.row_key -> document_metadata ===';
GO

IF OBJECT_ID('dbo.pipeline_queue', 'U') IS NULL
BEGIN
    PRINT 'Skipping: dbo.pipeline_queue does not exist';
END
ELSE
BEGIN
    DECLARE @deleted_orphans INT = 0;

    DELETE pq
    FROM dbo.pipeline_queue pq
    LEFT JOIN dbo.document_metadata dm ON dm.row_key = pq.row_key
    WHERE dm.row_key IS NULL;

    SET @deleted_orphans = @@ROWCOUNT;
    PRINT 'Deleted orphan rows from pipeline_queue: ' + CAST(@deleted_orphans AS NVARCHAR(20));

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE object_id = OBJECT_ID('dbo.pipeline_queue')
          AND name = 'idx_pipeline_queue_row_key'
    )
    BEGIN
        CREATE NONCLUSTERED INDEX idx_pipeline_queue_row_key
            ON dbo.pipeline_queue (row_key);
        PRINT 'Created index idx_pipeline_queue_row_key';
    END
    ELSE
        PRINT 'Index idx_pipeline_queue_row_key already exists';

    DECLARE @existing_fk SYSNAME = NULL;
    DECLARE @delete_action INT = NULL;

    SELECT TOP 1
        @existing_fk = fk.name,
        @delete_action = fk.delete_referential_action
    FROM sys.foreign_keys fk
    JOIN sys.foreign_key_columns fkc
      ON fkc.constraint_object_id = fk.object_id
    WHERE fk.parent_object_id = OBJECT_ID('dbo.pipeline_queue')
      AND fkc.parent_column_id = COLUMNPROPERTY(OBJECT_ID('dbo.pipeline_queue'), 'row_key', 'ColumnId')
      AND fk.referenced_object_id = OBJECT_ID('dbo.document_metadata')
      AND fkc.referenced_column_id = COLUMNPROPERTY(OBJECT_ID('dbo.document_metadata'), 'row_key', 'ColumnId');

    IF @existing_fk IS NOT NULL AND @delete_action = 1
    BEGIN
        PRINT 'FK already present with ON DELETE CASCADE: ' + @existing_fk;
    END
    ELSE
    BEGIN
        DECLARE @sql NVARCHAR(MAX);

        IF @existing_fk IS NOT NULL
        BEGIN
            SET @sql = N'ALTER TABLE dbo.pipeline_queue DROP CONSTRAINT ' + QUOTENAME(@existing_fk) + N';';
            EXEC sp_executesql @sql;
            PRINT 'Dropped existing FK: ' + @existing_fk;
        END

        IF EXISTS (
            SELECT 1
            FROM sys.foreign_keys
            WHERE parent_object_id = OBJECT_ID('dbo.pipeline_queue')
              AND name = 'FK_pipeline_queue_document_metadata'
        )
        BEGIN
            ALTER TABLE dbo.pipeline_queue
                DROP CONSTRAINT FK_pipeline_queue_document_metadata;
        END

        ALTER TABLE dbo.pipeline_queue
            WITH CHECK ADD CONSTRAINT FK_pipeline_queue_document_metadata
            FOREIGN KEY (row_key)
            REFERENCES dbo.document_metadata(row_key)
            ON DELETE CASCADE;

        ALTER TABLE dbo.pipeline_queue
            CHECK CONSTRAINT FK_pipeline_queue_document_metadata;

        PRINT 'Created FK_pipeline_queue_document_metadata with ON DELETE CASCADE';
    END
END
GO

PRINT '=== Verification: pipeline_queue FK ===';
SELECT
    fk.name AS fk_name,
    OBJECT_SCHEMA_NAME(fk.parent_object_id) + '.' + OBJECT_NAME(fk.parent_object_id) AS child_table,
    OBJECT_SCHEMA_NAME(fk.referenced_object_id) + '.' + OBJECT_NAME(fk.referenced_object_id) AS parent_table,
    fk.delete_referential_action_desc AS on_delete,
    fk.is_disabled,
    fk.is_not_trusted
FROM sys.foreign_keys fk
WHERE fk.parent_object_id = OBJECT_ID('dbo.pipeline_queue')
ORDER BY fk.name;
GO

PRINT '=== Migration 023 complete ===';
GO
