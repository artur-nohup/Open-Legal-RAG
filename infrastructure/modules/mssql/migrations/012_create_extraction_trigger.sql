-- 012_create_extraction_trigger.sql
-- Extraction pipeline trigger: when extraction_status is set to 'pending',
-- enqueue the row_key for the extraction worker via the sync function's
-- extraction-enqueue HTTP endpoint.
--
-- Run: sqlcmd -S <server>.database.windows.net -d datamanager -U REDACTED -P "<password>" -i 012_create_extraction_trigger.sql
--
-- Prerequisites:
--   1. document_metadata table (001) with extraction_status column (011)
--   2. Database master key (005)

-- ============================================================================
-- Step 1: Create extraction_queue staging table (same pattern as sync_queue)
-- ============================================================================
IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = 'extraction_queue')
BEGIN
    CREATE TABLE extraction_queue (
        id           BIGINT IDENTITY(1,1) PRIMARY KEY,
        row_key      NVARCHAR(500) NOT NULL,
        queued_at    DATETIMEOFFSET NOT NULL DEFAULT SYSDATETIMEOFFSET(),
        processed_at DATETIMEOFFSET NULL
    );
    PRINT 'Created extraction_queue table';
END;

-- Filtered index for efficient unprocessed lookups
IF NOT EXISTS (SELECT * FROM sys.indexes WHERE name = 'idx_extraction_queue_unprocessed')
    CREATE INDEX idx_extraction_queue_unprocessed
    ON extraction_queue (queued_at)
    WHERE processed_at IS NULL;

-- Index for DISTINCT row_key queries on unprocessed entries
IF NOT EXISTS (SELECT * FROM sys.indexes WHERE name = 'idx_extraction_queue_row_key_unprocessed')
    CREATE INDEX idx_extraction_queue_row_key_unprocessed
    ON extraction_queue (row_key)
    WHERE processed_at IS NULL;

-- ============================================================================
-- Step 2: Create trigger on document_metadata for extraction_status changes
-- ============================================================================
GO
CREATE OR ALTER TRIGGER trg_extraction_enqueue
ON document_metadata
AFTER INSERT, UPDATE
AS
BEGIN
    SET NOCOUNT ON;

    -- Exit immediately if extraction_status was not part of this UPDATE.
    -- For INSERTs, COLUMNS_UPDATED() covers all columns, so the check passes.
    IF NOT UPDATE(extraction_status)
        RETURN;

    -- Collect row_keys where extraction_status is 'pending'
    -- For INSERTs: new rows with extraction_status = 'pending'
    -- For UPDATEs: rows where extraction_status changed TO 'pending'
    DECLARE @affected TABLE (row_key NVARCHAR(500));

    INSERT INTO @affected (row_key)
    SELECT i.row_key
    FROM inserted i
    WHERE i.extraction_status = 'pending';

    -- Early exit if no rows need extraction
    IF NOT EXISTS (SELECT 1 FROM @affected)
        RETURN;

    -- Queue affected row_keys for processing
    INSERT INTO extraction_queue (row_key)
    SELECT row_key FROM @affected;

    -- Best-effort HTTP notification to wake up the Function App.
    -- Uses the anonymous HTTP trigger (sp_invoke_external_rest_endpoint
    -- only supports JSON payloads, so Storage Queue XML API won't work).
    BEGIN TRY
        DECLARE @response NVARCHAR(MAX);
        DECLARE @url NVARCHAR(MAX) = N'https://REDACTED.azurewebsites.net/api/extraction-enqueue';
        DECLARE @payload NVARCHAR(MAX) = N'{"source":"sql_trigger"}';

        EXEC sp_invoke_external_rest_endpoint
            @url = @url,
            @method = 'POST',
            @payload = @payload,
            @timeout = 2,
            @response = @response OUTPUT;
    END TRY
    BEGIN CATCH
        -- Silently swallow errors -- extraction_queue entry is the durable record.
        -- Daily reconciliation timer will catch up if the HTTP call fails.
        DECLARE @err_msg NVARCHAR(4000) = ERROR_MESSAGE();
    END CATCH;
END;
GO

PRINT 'Created trigger trg_extraction_enqueue on document_metadata';
