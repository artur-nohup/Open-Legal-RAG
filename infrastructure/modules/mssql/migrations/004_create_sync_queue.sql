-- 004_create_sync_queue.sql
-- Staging table for pending blob metadata syncs (push-based model)
--
-- Run: sqlcmd -S <server>.database.windows.net -d datamanager -U REDACTED -P "<password>" -i 004_create_sync_queue.sql

IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = 'sync_queue')
BEGIN
    CREATE TABLE sync_queue (
        id           BIGINT IDENTITY(1,1) PRIMARY KEY,
        row_key      NVARCHAR(500) NOT NULL,
        blob_url     NVARCHAR(MAX) NULL,  -- captured from deleted rows (physical DELETEs)
        queued_at    DATETIMEOFFSET NOT NULL DEFAULT SYSDATETIMEOFFSET(),
        processed_at DATETIMEOFFSET NULL
    );
    PRINT 'Created sync_queue table';
END;

-- Filtered index for efficient unprocessed lookups
IF NOT EXISTS (SELECT * FROM sys.indexes WHERE name = 'idx_sync_queue_unprocessed')
    CREATE INDEX idx_sync_queue_unprocessed
    ON sync_queue (queued_at)
    WHERE processed_at IS NULL;

-- Index for DISTINCT row_key queries on unprocessed entries
IF NOT EXISTS (SELECT * FROM sys.indexes WHERE name = 'idx_sync_queue_row_key_unprocessed')
    CREATE INDEX idx_sync_queue_row_key_unprocessed
    ON sync_queue (row_key)
    WHERE processed_at IS NULL;
