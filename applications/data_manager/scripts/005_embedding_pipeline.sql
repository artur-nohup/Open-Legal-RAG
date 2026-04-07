-- Migration 005: Embedding pipeline step
--
-- Adds the embedding step to the unified pipeline state machine.
-- Creates document_embeddings output table, embedding_queue staging table,
-- and extends the trg_pipeline_enqueue trigger to handle embedding enqueuing.
--
-- The embedding step is gated on chunking_done = 1.  When a document has
-- chunks ready and embedding_should = 1, it gets enqueued for embedding.
--
-- Run: sqlcmd -S REDACTED.database.windows.net -d datamanager \
--             -U REDACTED -P '...' -i 005_embedding_pipeline.sql

-- =============================================================================
-- 1. Add embedding columns to document_metadata
-- =============================================================================

IF NOT EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'embedding_should'
)
BEGIN
    ALTER TABLE document_metadata ADD
        embedding_should  BIT           NOT NULL DEFAULT 0,
        embedding_done    BIT           NOT NULL DEFAULT 0,
        embedding_error   NVARCHAR(MAX) NULL;
    PRINT 'Added embedding_should, embedding_done, embedding_error columns';
END
ELSE
    PRINT 'embedding_should column already exists, skipping';
GO

-- =============================================================================
-- 2. Filtered index for pending embeddings
-- =============================================================================

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'idx_dm_embedding_pending'
)
BEGIN
    CREATE INDEX idx_dm_embedding_pending
    ON document_metadata (embedding_should, embedding_done)
    WHERE embedding_should = 1 AND embedding_done = 0 AND embedding_error IS NULL;
    PRINT 'Created index idx_dm_embedding_pending';
END
GO

-- =============================================================================
-- 3. Create document_embeddings output table
-- =============================================================================

IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = 'document_embeddings')
BEGIN
    CREATE TABLE document_embeddings (
        row_key       NVARCHAR(100)  PRIMARY KEY,
        output_json   NVARCHAR(MAX)  NOT NULL,
        completed_at  DATETIMEOFFSET NOT NULL DEFAULT SYSDATETIMEOFFSET(),
        CONSTRAINT fk_de_emb_document FOREIGN KEY (row_key)
            REFERENCES document_metadata(row_key) ON DELETE CASCADE
    );
    PRINT 'Created table document_embeddings';
END
ELSE
    PRINT 'Table document_embeddings already exists';
GO

-- =============================================================================
-- 4. Create embedding_queue staging table
-- =============================================================================

IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = 'embedding_queue')
BEGIN
    CREATE TABLE embedding_queue (
        id           BIGINT IDENTITY(1,1) PRIMARY KEY,
        row_key      NVARCHAR(100)  NOT NULL,
        queued_at    DATETIMEOFFSET NOT NULL DEFAULT SYSDATETIMEOFFSET(),
        processed_at DATETIMEOFFSET NULL
    );
    PRINT 'Created table embedding_queue';
END
ELSE
    PRINT 'Table embedding_queue already exists';
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('embedding_queue') AND name = 'idx_eq_unprocessed'
)
BEGIN
    CREATE INDEX idx_eq_unprocessed
    ON embedding_queue (processed_at)
    WHERE processed_at IS NULL;
    PRINT 'Created index idx_eq_unprocessed';
END
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('embedding_queue') AND name = 'idx_eq_row_key_unprocessed'
)
BEGIN
    CREATE INDEX idx_eq_row_key_unprocessed
    ON embedding_queue (row_key)
    WHERE processed_at IS NULL;
    PRINT 'Created index idx_eq_row_key_unprocessed';
END
GO

-- =============================================================================
-- 5. Extend unified pipeline trigger with embedding step
-- =============================================================================

CREATE OR ALTER TRIGGER trg_pipeline_enqueue
ON document_metadata
AFTER UPDATE
AS
BEGIN
    SET NOCOUNT ON;

    -- ── Extraction: enqueue rows that became ready ──
    INSERT INTO extraction_queue (row_key)
    SELECT i.row_key
    FROM inserted i
    INNER JOIN deleted d ON i.row_key = d.row_key
    WHERE
            i.extraction_should = 1
        AND i.extraction_done   = 0
        AND i.extraction_error  IS NULL
        AND (
               (d.extraction_should = 0 AND i.extraction_should = 1)
            OR (d.extraction_done   = 1 AND i.extraction_done   = 0)
            OR (d.extraction_error  IS NOT NULL AND i.extraction_error IS NULL)
        );

    -- ── Chunking: enqueue rows that became ready ──
    INSERT INTO chunking_queue (row_key)
    SELECT i.row_key
    FROM inserted i
    INNER JOIN deleted d ON i.row_key = d.row_key
    WHERE
            i.chunking_should   = 1
        AND i.extraction_done   = 1
        AND i.chunking_done     = 0
        AND i.chunking_error    IS NULL
        AND (
               (d.chunking_should  = 0 AND i.chunking_should  = 1)
            OR (d.extraction_done  = 0 AND i.extraction_done   = 1)
            OR (d.chunking_done    = 1 AND i.chunking_done     = 0)
            OR (d.chunking_error   IS NOT NULL AND i.chunking_error IS NULL)
        );

    -- ── Embedding: enqueue rows that became ready ──
    INSERT INTO embedding_queue (row_key)
    SELECT i.row_key
    FROM inserted i
    INNER JOIN deleted d ON i.row_key = d.row_key
    WHERE
            i.embedding_should  = 1
        AND i.chunking_done     = 1
        AND i.embedding_done    = 0
        AND i.embedding_error   IS NULL
        AND (
               (d.embedding_should = 0 AND i.embedding_should = 1)
            OR (d.chunking_done    = 0 AND i.chunking_done    = 1)
            OR (d.embedding_done   = 1 AND i.embedding_done   = 0)
            OR (d.embedding_error  IS NOT NULL AND i.embedding_error IS NULL)
        );

    -- ── Best-effort HTTP notification to the bridge function ──
    IF EXISTS (
        SELECT 1 FROM inserted i
        INNER JOIN deleted d ON i.row_key = d.row_key
        WHERE
            -- Check if any extraction row was enqueued
            (    i.extraction_should = 1 AND i.extraction_done = 0 AND i.extraction_error IS NULL
             AND (   (d.extraction_should = 0 AND i.extraction_should = 1)
                  OR (d.extraction_done = 1 AND i.extraction_done = 0)
                  OR (d.extraction_error IS NOT NULL AND i.extraction_error IS NULL)))
            -- Or any chunking row was enqueued
            OR
            (    i.chunking_should = 1 AND i.extraction_done = 1 AND i.chunking_done = 0 AND i.chunking_error IS NULL
             AND (   (d.chunking_should = 0 AND i.chunking_should = 1)
                  OR (d.extraction_done = 0 AND i.extraction_done = 1)
                  OR (d.chunking_done = 1 AND i.chunking_done = 0)
                  OR (d.chunking_error IS NOT NULL AND i.chunking_error IS NULL)))
            -- Or any embedding row was enqueued
            OR
            (    i.embedding_should = 1 AND i.chunking_done = 1 AND i.embedding_done = 0 AND i.embedding_error IS NULL
             AND (   (d.embedding_should = 0 AND i.embedding_should = 1)
                  OR (d.chunking_done = 0 AND i.chunking_done = 1)
                  OR (d.embedding_done = 1 AND i.embedding_done = 0)
                  OR (d.embedding_error IS NOT NULL AND i.embedding_error IS NULL)))
    )
    BEGIN
        BEGIN TRY
            DECLARE @response NVARCHAR(MAX);
            DECLARE @url NVARCHAR(MAX) = N'https://REDACTED.azurewebsites.net/api/pipeline-enqueue';
            DECLARE @payload NVARCHAR(MAX) = N'{"source":"sql_trigger"}';

            EXEC sp_invoke_external_rest_endpoint
                @url     = @url,
                @method  = 'POST',
                @payload = @payload,
                @timeout = 30,
                @response = @response OUTPUT;
        END TRY
        BEGIN CATCH
            -- Silently swallow errors -- staging table entries are the durable record.
            -- Daily reconciliation will catch up if the HTTP call fails.
            DECLARE @err_msg NVARCHAR(4000) = ERROR_MESSAGE();
        END CATCH;
    END;
END;
GO

PRINT 'Updated trigger trg_pipeline_enqueue with embedding step';
GO

PRINT 'Migration 005 complete';
