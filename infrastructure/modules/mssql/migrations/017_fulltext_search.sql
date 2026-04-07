-- Migration 017: Full-Text Search on extracted text
--
-- Problem: extracted text lives as JSON inside document_step_outputs.output_json
-- (step_id = 'extraction'). Full-Text Search cannot index inside JSON.
--
-- Solution:
--   1. Create document_extractions table with a plain extracted_text column
--   2. Backfill from document_step_outputs (~196K rows)
--   3. Create trigger to keep document_extractions in sync on new extractions
--   4. Create full-text catalog + index on extracted_text
--   5. Grant rule_validator SELECT on both tables
--
-- After running: rules can use queries like:
--   SELECT dm.row_key FROM document_metadata dm
--   JOIN document_extractions de ON de.row_key = dm.row_key
--   WHERE CONTAINS(de.extracted_text, 'Arbeitsvertrag AND Kündigung')
--
-- Run: sqlcmd -S REDACTED.database.windows.net -d datamanager \
--             -U REDACTED -P '...' -i 017_fulltext_search.sql


-- ============================================================================
-- PART 1: Create document_extractions table
-- ============================================================================

PRINT '=== PART 1: Create document_extractions table ===';
GO

IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name = 'document_extractions')
BEGIN
    CREATE TABLE document_extractions (
        row_key             NVARCHAR(100)  NOT NULL PRIMARY KEY,
        extracted_text      NVARCHAR(MAX)  NULL,
        content_length      INT            NULL,
        extractor_version   NVARCHAR(100)  NULL,
        extracted_at        DATETIMEOFFSET NULL,
        CONSTRAINT FK_extractions_metadata
            FOREIGN KEY (row_key) REFERENCES document_metadata(row_key)
    );
    PRINT 'Created table document_extractions';
END
ELSE
    PRINT 'Table document_extractions already exists';
GO


-- ============================================================================
-- PART 2: Backfill from document_step_outputs
-- ============================================================================

PRINT '=== PART 2: Backfill extracted text from document_step_outputs ===';
GO

DECLARE @backfilled INT = 0;

-- Use OPENJSON to handle extracted_text values longer than 4000 chars
-- (JSON_VALUE truncates at 4000, OPENJSON does not)
INSERT INTO document_extractions (row_key, extracted_text, content_length, extractor_version, extracted_at)
SELECT
    dso.row_key,
    txt.extracted_text,
    TRY_CAST(JSON_VALUE(dso.output_json, '$.content_length') AS INT),
    JSON_VALUE(dso.output_json, '$.extractor_version'),
    dso.completed_at
FROM document_step_outputs dso
CROSS APPLY (
    SELECT [value] AS extracted_text
    FROM OPENJSON(dso.output_json) WHERE [key] = 'extracted_text'
) txt
WHERE dso.step_id = 'extraction'
  AND dso.output_json IS NOT NULL
  AND NOT EXISTS (
      SELECT 1 FROM document_extractions de WHERE de.row_key = dso.row_key
  );

SET @backfilled = @@ROWCOUNT;
PRINT 'Backfilled ' + CAST(@backfilled AS NVARCHAR(20)) + ' rows into document_extractions';
GO


-- ============================================================================
-- PART 3: Trigger to keep document_extractions in sync
-- ============================================================================

PRINT '=== PART 3: Create sync trigger ===';
GO

CREATE OR ALTER TRIGGER trg_extraction_sync
ON document_step_outputs
AFTER INSERT, UPDATE
AS
BEGIN
    SET NOCOUNT ON;

    -- Only fire for extraction step outputs
    IF NOT EXISTS (SELECT 1 FROM inserted WHERE step_id = 'extraction')
        RETURN;

    MERGE document_extractions AS tgt
    USING (
        SELECT
            i.row_key,
            txt.extracted_text,
            TRY_CAST(JSON_VALUE(i.output_json, '$.content_length') AS INT) AS content_length,
            JSON_VALUE(i.output_json, '$.extractor_version') AS extractor_version,
            i.completed_at AS extracted_at
        FROM inserted i
        CROSS APPLY (
            SELECT [value] AS extracted_text
            FROM OPENJSON(i.output_json) WHERE [key] = 'extracted_text'
        ) txt
        WHERE i.step_id = 'extraction'
          AND i.output_json IS NOT NULL
    ) AS src
    ON tgt.row_key = src.row_key
    WHEN MATCHED THEN
        UPDATE SET
            tgt.extracted_text    = src.extracted_text,
            tgt.content_length    = src.content_length,
            tgt.extractor_version = src.extractor_version,
            tgt.extracted_at      = src.extracted_at
    WHEN NOT MATCHED THEN
        INSERT (row_key, extracted_text, content_length, extractor_version, extracted_at)
        VALUES (src.row_key, src.extracted_text, src.content_length, src.extractor_version, src.extracted_at);
END;
GO

PRINT 'Created trigger trg_extraction_sync on document_step_outputs';
GO


-- ============================================================================
-- PART 4: Full-Text Catalog + Index
-- ============================================================================

PRINT '=== PART 4: Create full-text catalog and index ===';
GO

IF NOT EXISTS (SELECT 1 FROM sys.fulltext_catalogs WHERE name = 'ftcat_documents')
BEGIN
    CREATE FULLTEXT CATALOG ftcat_documents AS DEFAULT;
    PRINT 'Created full-text catalog ftcat_documents';
END
ELSE
    PRINT 'Full-text catalog ftcat_documents already exists';
GO

IF NOT EXISTS (
    SELECT 1
    FROM sys.fulltext_indexes fi
    JOIN sys.tables t ON fi.object_id = t.object_id
    WHERE t.name = 'document_extractions'
)
BEGIN
    DECLARE @pk_index_name NVARCHAR(128);
    SELECT @pk_index_name = i.name
    FROM sys.indexes i
    JOIN sys.tables t ON i.object_id = t.object_id
    WHERE t.name = 'document_extractions'
      AND i.is_primary_key = 1;

    IF @pk_index_name IS NOT NULL
    BEGIN
        DECLARE @fts_sql NVARCHAR(MAX) = N'
            CREATE FULLTEXT INDEX ON document_extractions (
                extracted_text LANGUAGE 0  -- Neutral (mixed German/English content)
            )
            KEY INDEX ' + QUOTENAME(@pk_index_name) + N'
            ON ftcat_documents
            WITH (CHANGE_TRACKING = AUTO)';

        EXEC sp_executesql @fts_sql;
        PRINT 'Created full-text index on document_extractions.extracted_text (Neutral, auto change tracking)';
    END
    ELSE
        PRINT 'ERROR: Could not find primary key index on document_extractions';
END
ELSE
    PRINT 'Full-text index on document_extractions already exists';
GO


-- ============================================================================
-- PART 5: Grant rule_validator permissions
-- ============================================================================

PRINT '=== PART 5: Grant rule_validator permissions ===';
GO

GRANT SELECT ON document_extractions TO rule_validator;
PRINT 'Granted SELECT on document_extractions to rule_validator';
GO

GRANT SELECT ON document_step_outputs TO rule_validator;
PRINT 'Granted SELECT on document_step_outputs to rule_validator';
GO


-- ============================================================================
-- DONE
-- ============================================================================

PRINT '=== Migration 017 complete: Full-Text Search enabled ===';
PRINT '';
PRINT 'Full-text index is now populating in the background (CHANGE_TRACKING = AUTO).';
PRINT 'Check population status:';
PRINT '  SELECT FULLTEXTCATALOGPROPERTY(''ftcat_documents'', ''PopulateStatus'')';
PRINT '  -- 0 = idle, 1 = full population in progress, 2 = paused';
PRINT '';
PRINT 'Example rule queries:';
PRINT '  SELECT dm.row_key FROM document_metadata dm';
PRINT '  JOIN document_extractions de ON de.row_key = dm.row_key';
PRINT '  WHERE CONTAINS(de.extracted_text, ''Arbeitsvertrag AND Kündigung'')';
GO
