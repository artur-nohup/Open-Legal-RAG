-- Migration 004: Unified pipeline state machine
--
-- Replaces the ad-hoc extraction_status NVARCHAR column with a should/done/error
-- boolean pattern for each pipeline step.  Adds the chunking step and creates
-- the unified trg_pipeline_enqueue trigger that manages queue staging tables
-- for all steps.
--
-- State machine pattern per step:
--   {step}_should  BIT  -- operator declares this document needs the step
--   {step}_done    BIT  -- worker marks completion
--   {step}_error   NVARCHAR(MAX) NULL  -- worker records failure (NULL = no error)
--
-- A document is enqueued for a step when:
--   should=1 AND done=0 AND error IS NULL AND a relevant column just changed
-- The trigger detects transitions (0->1, 1->0, non-null->NULL) to avoid
-- re-enqueuing on unrelated updates.
--
-- Run: sqlcmd -S REDACTED.database.windows.net -d datamanager \
--             -U REDACTED -P '...' -i 004_unified_pipeline_schema.sql

-- =============================================================================
-- 0a. Add pipeline columns to document_metadata and migrate extraction_status
-- =============================================================================

-- ── Extraction step columns ──
IF NOT EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'extraction_should'
)
BEGIN
    ALTER TABLE document_metadata ADD
        extraction_should  BIT           NOT NULL DEFAULT 0,
        extraction_done    BIT           NOT NULL DEFAULT 0,
        extraction_error   NVARCHAR(MAX) NULL;
    PRINT 'Added extraction_should, extraction_done, extraction_error columns';
END
ELSE
    PRINT 'extraction_should column already exists, skipping';
GO

-- ── Chunking step columns ──
IF NOT EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'chunking_should'
)
BEGIN
    ALTER TABLE document_metadata ADD
        chunking_should    BIT           NOT NULL DEFAULT 0,
        chunking_done      BIT           NOT NULL DEFAULT 0,
        chunking_error     NVARCHAR(MAX) NULL;
    PRINT 'Added chunking_should, chunking_done, chunking_error columns';
END
ELSE
    PRINT 'chunking_should column already exists, skipping';
GO

-- ── Backfill from extraction_status ──
IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'extraction_status'
)
BEGIN
    -- Documents that had any active extraction status get extraction_should=1
    UPDATE document_metadata SET
        extraction_should = 1,
        extraction_done   = CASE WHEN extraction_status = 'extracted' THEN 1 ELSE 0 END,
        extraction_error  = CASE WHEN extraction_status = 'failed' THEN 'legacy - check logs' ELSE NULL END
    WHERE extraction_status IN ('extracted', 'failed', 'queued');

    -- 'pending' rows were awaiting extraction — mark as should + not done
    UPDATE document_metadata SET
        extraction_should = 1,
        extraction_done   = 0,
        extraction_error  = NULL
    WHERE extraction_status = 'pending';

    -- 'skip' rows stay at default (should=0, done=0, error=NULL)

    PRINT 'Backfilled pipeline columns from extraction_status';
END
ELSE
    PRINT 'extraction_status column already dropped, skipping backfill';
GO

-- ── Drop old extraction_status infrastructure ──
DROP TRIGGER IF EXISTS trg_extraction_enqueue;
PRINT 'Dropped trigger trg_extraction_enqueue (if existed)';
GO

DROP INDEX IF EXISTS idx_document_metadata_extraction_status ON document_metadata;
PRINT 'Dropped index idx_document_metadata_extraction_status (if existed)';
GO

IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'extraction_status'
)
BEGIN
    ALTER TABLE document_metadata DROP COLUMN extraction_status;
    PRINT 'Dropped column extraction_status';
END
ELSE
    PRINT 'extraction_status column already removed';
GO

-- ── Indexes for pipeline queries ──
IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'idx_dm_extraction_pending'
)
BEGIN
    CREATE INDEX idx_dm_extraction_pending
    ON document_metadata (extraction_should, extraction_done)
    WHERE extraction_should = 1 AND extraction_done = 0 AND extraction_error IS NULL;
    PRINT 'Created index idx_dm_extraction_pending';
END
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'idx_dm_chunking_pending'
)
BEGIN
    CREATE INDEX idx_dm_chunking_pending
    ON document_metadata (chunking_should, chunking_done)
    WHERE chunking_should = 1 AND chunking_done = 0 AND chunking_error IS NULL;
    PRINT 'Created index idx_dm_chunking_pending';
END
GO


-- =============================================================================
-- 0b. Retrofit document_extractions to JSON output pattern
-- =============================================================================

-- ── Add new columns ──
IF NOT EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_extractions') AND name = 'output_json'
)
BEGIN
    ALTER TABLE document_extractions ADD
        output_json   NVARCHAR(MAX) NULL,
        completed_at  DATETIMEOFFSET NULL;
    PRINT 'Added output_json and completed_at columns to document_extractions';
END
ELSE
    PRINT 'output_json column already exists on document_extractions, skipping';
GO

-- ── Backfill output_json from existing columns ──
-- Build a JSON object from the legacy columns for each existing row.
IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_extractions') AND name = 'extracted_text'
)
BEGIN
    UPDATE document_extractions SET
        output_json = (
            SELECT
                de.extracted_text,
                de.content_length,
                de.extractor_version,
                JSON_QUERY(de.extraction_meta) AS extraction_meta
            FOR JSON PATH, WITHOUT_ARRAY_WRAPPER
        ),
        completed_at = ISNULL(extracted_at, SYSDATETIMEOFFSET())
    FROM document_extractions de
    WHERE de.row_key = document_extractions.row_key
      AND document_extractions.output_json IS NULL;

    PRINT 'Backfilled output_json from legacy columns';
END
ELSE
    PRINT 'extracted_text column already removed, skipping backfill';
GO

-- ── Make NOT NULL after backfill ──
-- For rows that still have NULL output_json (empty table edge case), set a default
IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_extractions') AND name = 'output_json'
      AND is_nullable = 1
)
BEGIN
    -- Ensure no NULLs remain (shouldn't happen unless table was empty or had NULLs)
    UPDATE document_extractions SET output_json = '{}' WHERE output_json IS NULL;
    UPDATE document_extractions SET completed_at = SYSDATETIMEOFFSET() WHERE completed_at IS NULL;

    ALTER TABLE document_extractions ALTER COLUMN output_json NVARCHAR(MAX) NOT NULL;
    ALTER TABLE document_extractions ALTER COLUMN completed_at DATETIMEOFFSET NOT NULL;
    PRINT 'Made output_json and completed_at NOT NULL';
END
GO

-- ── Add defaults for new inserts ──
-- completed_at gets a default so workers only need to supply output_json
IF NOT EXISTS (
    SELECT 1 FROM sys.default_constraints dc
    JOIN sys.columns c ON dc.parent_object_id = c.object_id AND dc.parent_column_id = c.column_id
    WHERE c.object_id = OBJECT_ID('document_extractions') AND c.name = 'completed_at'
)
BEGIN
    ALTER TABLE document_extractions ADD CONSTRAINT DF_de_completed_at DEFAULT SYSDATETIMEOFFSET() FOR completed_at;
    PRINT 'Added default constraint for completed_at';
END
GO

-- ── Drop legacy columns ──
IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_extractions') AND name = 'extracted_text'
)
BEGIN
    -- Drop the default constraint on extracted_at first (if any)
    DECLARE @def_name NVARCHAR(200);
    SELECT @def_name = dc.name
    FROM sys.default_constraints dc
    JOIN sys.columns c ON dc.parent_object_id = c.object_id AND dc.parent_column_id = c.column_id
    WHERE c.object_id = OBJECT_ID('document_extractions') AND c.name = 'extracted_at';

    IF @def_name IS NOT NULL
        EXEC('ALTER TABLE document_extractions DROP CONSTRAINT ' + @def_name);

    ALTER TABLE document_extractions DROP COLUMN extracted_text, extraction_meta, content_length, extractor_version, extracted_at;
    PRINT 'Dropped legacy columns from document_extractions';
END
ELSE
    PRINT 'Legacy columns already removed from document_extractions';
GO


-- =============================================================================
-- 0c. Create document_chunks table
-- =============================================================================

IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = 'document_chunks')
BEGIN
    CREATE TABLE document_chunks (
        row_key       NVARCHAR(100)  PRIMARY KEY,
        output_json   NVARCHAR(MAX)  NOT NULL,
        completed_at  DATETIMEOFFSET NOT NULL DEFAULT SYSDATETIMEOFFSET(),
        CONSTRAINT fk_dc_document FOREIGN KEY (row_key)
            REFERENCES document_metadata(row_key) ON DELETE CASCADE
    );
    PRINT 'Created table document_chunks';
END
ELSE
    PRINT 'Table document_chunks already exists';
GO


-- =============================================================================
-- 0d. Create chunking_queue staging table
-- =============================================================================

IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = 'chunking_queue')
BEGIN
    CREATE TABLE chunking_queue (
        id           BIGINT IDENTITY(1,1) PRIMARY KEY,
        row_key      NVARCHAR(100)  NOT NULL,
        queued_at    DATETIMEOFFSET NOT NULL DEFAULT SYSDATETIMEOFFSET(),
        processed_at DATETIMEOFFSET NULL
    );
    PRINT 'Created table chunking_queue';
END
ELSE
    PRINT 'Table chunking_queue already exists';
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('chunking_queue') AND name = 'idx_cq_unprocessed'
)
BEGIN
    CREATE INDEX idx_cq_unprocessed
    ON chunking_queue (processed_at)
    WHERE processed_at IS NULL;
    PRINT 'Created index idx_cq_unprocessed';
END
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('chunking_queue') AND name = 'idx_cq_row_key_unprocessed'
)
BEGIN
    CREATE INDEX idx_cq_row_key_unprocessed
    ON chunking_queue (row_key)
    WHERE processed_at IS NULL;
    PRINT 'Created index idx_cq_row_key_unprocessed';
END
GO


-- =============================================================================
-- 0e. Unified pipeline trigger
-- =============================================================================
-- Replaces trg_extraction_enqueue with a single trigger that manages all
-- pipeline steps.  Fires only on UPDATE (operators set should=1 via UPDATE,
-- workers set done=1 via UPDATE).
--
-- Enqueue logic per step:
--   1. Current state must be: should=1, done=0, error IS NULL
--   2. At least one relevant column must have transitioned:
--      - should: 0 -> 1
--      - done: 1 -> 0
--      - error: non-NULL -> NULL
--      - (for downstream steps) previous step done: 0 -> 1
--
-- After enqueuing, makes a best-effort HTTP POST to the bridge function
-- so it can drain the staging tables into Storage Queues.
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
        -- Current state must be eligible
            i.extraction_should = 1
        AND i.extraction_done   = 0
        AND i.extraction_error  IS NULL
        -- At least one relevant transition occurred
        AND (
               (d.extraction_should = 0 AND i.extraction_should = 1)  -- should turned on
            OR (d.extraction_done   = 1 AND i.extraction_done   = 0)  -- done reset
            OR (d.extraction_error  IS NOT NULL AND i.extraction_error IS NULL)  -- error cleared
        );

    -- ── Chunking: enqueue rows that became ready ──
    INSERT INTO chunking_queue (row_key)
    SELECT i.row_key
    FROM inserted i
    INNER JOIN deleted d ON i.row_key = d.row_key
    WHERE
        -- Current state must be eligible (including upstream done)
            i.chunking_should   = 1
        AND i.extraction_done   = 1
        AND i.chunking_done     = 0
        AND i.chunking_error    IS NULL
        -- At least one relevant transition occurred
        AND (
               (d.chunking_should  = 0 AND i.chunking_should  = 1)  -- should turned on
            OR (d.extraction_done  = 0 AND i.extraction_done   = 1)  -- upstream just completed
            OR (d.chunking_done    = 1 AND i.chunking_done     = 0)  -- done reset
            OR (d.chunking_error   IS NOT NULL AND i.chunking_error IS NULL)  -- error cleared
        );

    -- ── Best-effort HTTP notification to the bridge function ──
    -- Only fire if we actually enqueued something.  The bridge function
    -- drains staging tables into Storage Queues for the Container App workers.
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

PRINT 'Created trigger trg_pipeline_enqueue on document_metadata';
GO

PRINT 'Migration 004 complete';
