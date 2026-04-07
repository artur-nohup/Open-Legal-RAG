-- 002_add_index_status.sql
-- Add index_status column and enable Change Tracking for SQL trigger binding
--
-- Run: sqlcmd -S <server>.database.windows.net -d datamanager -U REDACTED -P "<password>" -i 002_add_index_status.sql

-- Add index_status column (default 'pending' = not yet evaluated)
IF NOT EXISTS (
    SELECT * FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'index_status'
)
BEGIN
    ALTER TABLE document_metadata ADD index_status NVARCHAR(20) DEFAULT 'pending' NOT NULL;
    PRINT 'Added index_status column';
END;

-- Index for filtering by index_status
IF NOT EXISTS (SELECT * FROM sys.indexes WHERE name = 'idx_document_metadata_index_status')
    CREATE INDEX idx_document_metadata_index_status ON document_metadata (index_status);

-- Enable Change Tracking on the database (required for SQL trigger binding)
IF NOT EXISTS (
    SELECT * FROM sys.change_tracking_databases
    WHERE database_id = DB_ID()
)
BEGIN
    ALTER DATABASE CURRENT
    SET CHANGE_TRACKING = ON
    (CHANGE_RETENTION = 2 DAYS, AUTO_CLEANUP = ON);
    PRINT 'Enabled Change Tracking on database';
END;

-- Enable Change Tracking on the table
IF NOT EXISTS (
    SELECT * FROM sys.change_tracking_tables
    WHERE object_id = OBJECT_ID('document_metadata')
)
BEGIN
    ALTER TABLE document_metadata ENABLE CHANGE_TRACKING;
    PRINT 'Enabled Change Tracking on document_metadata table';
END;
