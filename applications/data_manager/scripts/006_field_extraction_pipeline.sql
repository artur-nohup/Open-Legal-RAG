-- Migration 006: Field extraction pipeline step
--
-- Adds the field_extraction step to the unified pipeline state machine.
-- This step sits between extraction and chunking: extraction -> field_extraction -> chunking -> embedding
--
-- Creates document_field_extractions output table, field_extraction_queue staging table,
-- and extends the trg_pipeline_enqueue trigger to handle field_extraction enqueuing.
--
-- The field_extraction step is gated on extraction_done = 1.
-- The chunking step gate is updated to also check field_extraction when enabled.
-- Documents where a stop condition matches get field_extraction_stopped = 1,
-- which prevents downstream chunking/embedding.
--
-- Run: sqlcmd -S REDACTED.database.windows.net -d datamanager \
--             -U REDACTED -P '...' -i 006_field_extraction_pipeline.sql

-- =============================================================================
-- 1. Add field_extraction columns to document_metadata
-- =============================================================================

IF NOT EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'field_extraction_should'
)
BEGIN
    ALTER TABLE document_metadata ADD
        field_extraction_should  BIT           NOT NULL DEFAULT 0,
        field_extraction_done    BIT           NOT NULL DEFAULT 0,
        field_extraction_error   NVARCHAR(MAX) NULL,
        field_extraction_stopped BIT           NOT NULL DEFAULT 0,
        field_extraction_config  NVARCHAR(MAX) NULL;
    PRINT 'Added field_extraction columns to document_metadata';
END
ELSE
    PRINT 'field_extraction_should column already exists, skipping';
GO

-- =============================================================================
-- 2. Filtered index for pending field extractions
-- =============================================================================

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'idx_dm_field_extraction_pending'
)
BEGIN
    CREATE INDEX idx_dm_field_extraction_pending
    ON document_metadata (field_extraction_should, field_extraction_done)
    WHERE field_extraction_should = 1 AND field_extraction_done = 0 AND field_extraction_error IS NULL;
    PRINT 'Created index idx_dm_field_extraction_pending';
END
GO

-- =============================================================================
-- 3. Create document_field_extractions output table
-- =============================================================================

IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = 'document_field_extractions')
BEGIN
    CREATE TABLE document_field_extractions (
        row_key       NVARCHAR(100)  PRIMARY KEY,
        output_json   NVARCHAR(MAX)  NOT NULL,
        completed_at  DATETIMEOFFSET NOT NULL DEFAULT SYSDATETIMEOFFSET(),
        CONSTRAINT fk_de_field_ext_document FOREIGN KEY (row_key)
            REFERENCES document_metadata(row_key) ON DELETE CASCADE
    );
    PRINT 'Created table document_field_extractions';
END
ELSE
    PRINT 'Table document_field_extractions already exists';
GO

-- =============================================================================
-- 4. Create field_extraction_queue staging table
-- =============================================================================

IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = 'field_extraction_queue')
BEGIN
    CREATE TABLE field_extraction_queue (
        id           BIGINT IDENTITY(1,1) PRIMARY KEY,
        row_key      NVARCHAR(100)  NOT NULL,
        queued_at    DATETIMEOFFSET NOT NULL DEFAULT SYSDATETIMEOFFSET(),
        processed_at DATETIMEOFFSET NULL
    );
    PRINT 'Created table field_extraction_queue';
END
ELSE
    PRINT 'Table field_extraction_queue already exists';
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('field_extraction_queue') AND name = 'idx_feq_unprocessed'
)
BEGIN
    CREATE INDEX idx_feq_unprocessed
    ON field_extraction_queue (processed_at)
    WHERE processed_at IS NULL;
    PRINT 'Created index idx_feq_unprocessed';
END
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('field_extraction_queue') AND name = 'idx_feq_row_key_unprocessed'
)
BEGIN
    CREATE INDEX idx_feq_row_key_unprocessed
    ON field_extraction_queue (row_key)
    WHERE processed_at IS NULL;
    PRINT 'Created index idx_feq_row_key_unprocessed';
END
GO

-- =============================================================================
-- 5. Replace unified pipeline trigger with 4-step version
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

    -- ── Field Extraction: enqueue rows that became ready ──
    -- Gates on extraction_done = 1
    INSERT INTO field_extraction_queue (row_key)
    SELECT i.row_key
    FROM inserted i
    INNER JOIN deleted d ON i.row_key = d.row_key
    WHERE
            i.field_extraction_should = 1
        AND i.extraction_done         = 1
        AND i.field_extraction_done   = 0
        AND i.field_extraction_error  IS NULL
        AND (
               (d.field_extraction_should = 0 AND i.field_extraction_should = 1)
            OR (d.extraction_done         = 0 AND i.extraction_done         = 1)
            OR (d.field_extraction_done   = 1 AND i.field_extraction_done   = 0)
            OR (d.field_extraction_error  IS NOT NULL AND i.field_extraction_error IS NULL)
        );

    -- ── Chunking: enqueue rows that became ready ──
    -- Gates on extraction_done = 1 AND either:
    --   (a) field_extraction is not enabled (field_extraction_should = 0), OR
    --   (b) field_extraction is done AND not stopped
    INSERT INTO chunking_queue (row_key)
    SELECT i.row_key
    FROM inserted i
    INNER JOIN deleted d ON i.row_key = d.row_key
    WHERE
            i.chunking_should   = 1
        AND i.extraction_done   = 1
        AND (i.field_extraction_should = 0
             OR (i.field_extraction_done = 1 AND i.field_extraction_stopped = 0))
        AND i.chunking_done     = 0
        AND i.chunking_error    IS NULL
        AND (
               (d.chunking_should  = 0 AND i.chunking_should  = 1)
            OR (d.extraction_done  = 0 AND i.extraction_done   = 1)
            OR (d.field_extraction_done = 0 AND i.field_extraction_done = 1)
            OR (d.field_extraction_should = 1 AND i.field_extraction_should = 0)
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
            -- Or any field_extraction row was enqueued
            OR
            (    i.field_extraction_should = 1 AND i.extraction_done = 1 AND i.field_extraction_done = 0 AND i.field_extraction_error IS NULL
             AND (   (d.field_extraction_should = 0 AND i.field_extraction_should = 1)
                  OR (d.extraction_done = 0 AND i.extraction_done = 1)
                  OR (d.field_extraction_done = 1 AND i.field_extraction_done = 0)
                  OR (d.field_extraction_error IS NOT NULL AND i.field_extraction_error IS NULL)))
            -- Or any chunking row was enqueued
            OR
            (    i.chunking_should = 1 AND i.extraction_done = 1
             AND (i.field_extraction_should = 0 OR (i.field_extraction_done = 1 AND i.field_extraction_stopped = 0))
             AND i.chunking_done = 0 AND i.chunking_error IS NULL
             AND (   (d.chunking_should = 0 AND i.chunking_should = 1)
                  OR (d.extraction_done = 0 AND i.extraction_done = 1)
                  OR (d.field_extraction_done = 0 AND i.field_extraction_done = 1)
                  OR (d.field_extraction_should = 1 AND i.field_extraction_should = 0)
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

PRINT 'Updated trigger trg_pipeline_enqueue with field_extraction step';
GO

PRINT 'Migration 006 complete';
