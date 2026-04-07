-- Migration 029: Drop legacy index_status column from document_system_state
--
-- index_status (pending/excluded/indexed/error) is dead weight from before the
-- modular DAG pipeline. No worker, trigger, or stored procedure reads or writes it.
-- All pipeline state lives in document_step_state. The column and its UI surface
-- have been removed from the index_manager application.
--
-- DEPLOYMENT ORDER: Deploy the updated index_manager BEFORE running this migration.

-- Safety check: warn if any active rule references index_status in where_sql
IF EXISTS (
    SELECT 1
    FROM pipeline_rules
    WHERE is_active = 1
      AND where_sql LIKE '%index_status%'
)
BEGIN
    RAISERROR('WARNING: Active rule(s) reference index_status in where_sql. Review before proceeding.', 16, 1);
    RETURN;
END;

-- Drop index on index_status
IF EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE name = 'idx_dss_index_status'
      AND object_id = OBJECT_ID('document_system_state')
)
BEGIN
    DROP INDEX idx_dss_index_status ON document_system_state;
    PRINT 'Dropped index idx_dss_index_status';
END;

-- Drop default constraint on index_status
DECLARE @default_name NVARCHAR(256);
SELECT @default_name = dc.name
FROM sys.default_constraints dc
JOIN sys.columns c ON dc.parent_object_id = c.object_id AND dc.parent_column_id = c.column_id
WHERE dc.parent_object_id = OBJECT_ID('document_system_state')
  AND c.name = 'index_status';

IF @default_name IS NOT NULL
BEGIN
    EXEC('ALTER TABLE document_system_state DROP CONSTRAINT [' + @default_name + ']');
    PRINT 'Dropped default constraint ' + @default_name;
END;

-- Drop the column
IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_system_state')
      AND name = 'index_status'
)
BEGIN
    ALTER TABLE document_system_state DROP COLUMN index_status;
    PRINT 'Dropped column index_status from document_system_state';
END;

PRINT 'Migration 029 complete: index_status removed from document_system_state';
