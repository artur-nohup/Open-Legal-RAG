-- 003_create_sync_failures.sql
-- Dead-letter table for failed pipeline operations in pipeline_bridge
--
-- Run: sqlcmd -S <server>.database.windows.net -d datamanager -U REDACTED -P "<password>" -i 003_create_sync_failures.sql

IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = 'sync_failures')
BEGIN
    CREATE TABLE sync_failures (
        id              INT IDENTITY(1,1) PRIMARY KEY,
        row_key         NVARCHAR(500) NOT NULL,
        blob_url        NVARCHAR(MAX) NOT NULL,
        error_message   NVARCHAR(MAX) NOT NULL,
        failed_at       DATETIMEOFFSET NOT NULL DEFAULT SYSDATETIMEOFFSET(),
        retry_count     INT NOT NULL DEFAULT 0,
        resolved_at     DATETIMEOFFSET NULL
    );
    PRINT 'Created sync_failures table';
END;

-- Filtered index for querying unresolved failures
IF NOT EXISTS (SELECT * FROM sys.indexes WHERE name = 'idx_sync_failures_unresolved')
    CREATE INDEX idx_sync_failures_unresolved
    ON sync_failures (retry_count, failed_at)
    WHERE resolved_at IS NULL;
