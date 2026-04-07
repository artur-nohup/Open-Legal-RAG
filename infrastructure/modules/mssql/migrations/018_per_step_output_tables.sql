-- Migration 018: Per-step typed output tables
--
-- Replaces the single document_step_outputs table (and the 017 shadow table
-- document_extractions) with dedicated, strongly-typed tables per pipeline step.
--
-- Clean slate — no data migration needed.
--
-- Tables created:
--   1:1 (one row per document):
--     extraction_outputs, field_extraction_outputs, indexing_outputs
--   1:N (per-chunk rows + per-document run metadata):
--     chunking_runs + chunking_outputs
--     embedding_runs + embedding_outputs
--     anonymisation_runs + anonymisation_outputs
--
-- Also:
--   - Drops trg_extraction_sync (017), document_extractions (017/011),
--     document_step_outputs
--   - Recreates ftcat_documents fulltext catalog with fulltext index on
--     extraction_outputs.extracted_text (LANGUAGE 0 — Neutral)
--   - Grants SELECT on all new tables to rule_validator
--   - Full pipeline reset: clears queue, step state, rules, versions,
--     and resets document_system_state.index_status to 'pending'
--   - Recreates sp_sync_all_rules: replaces LEFT JOIN document_step_outputs
--     with UNION ALL of per-step output tables (extraction_outputs,
--     field_extraction_outputs, chunking_runs, embedding_runs,
--     anonymisation_runs, indexing_outputs)
--
-- Run: sqlcmd -S REDACTED.database.windows.net -d datamanager \
--             -U REDACTED -P '...' -i 018_per_step_output_tables.sql


-- ============================================================================
-- PART 1: Reset pipeline state
-- ============================================================================

PRINT '=== PART 1: Reset pipeline state ===';
GO

-- Clear pipeline queue first (no FKs pointing at it)
TRUNCATE TABLE pipeline_queue;
PRINT 'Truncated pipeline_queue';
GO

-- Clear step state (has FK to pipeline_rules with ON DELETE SET NULL, safe to DELETE)
DELETE FROM document_step_state;
PRINT 'Deleted all rows from document_step_state';
GO

-- Clear rules (FK order: versions → rule_steps → rules)
DELETE FROM pipeline_rule_versions;
PRINT 'Deleted all rows from pipeline_rule_versions';
GO

DELETE FROM pipeline_rule_steps;
PRINT 'Deleted all rows from pipeline_rule_steps';
GO

DELETE FROM pipeline_rules;
PRINT 'Deleted all rows from pipeline_rules';
GO

-- Reset all documents to 'pending' — no pipeline data lost, just status
UPDATE document_system_state SET index_status = 'pending';
PRINT 'Reset all document_system_state.index_status to pending (rows: ' + CAST(@@ROWCOUNT AS NVARCHAR(20)) + ')';
GO


-- ============================================================================
-- PART 2: Drop old objects from migration 017 and the old output table
-- ============================================================================

PRINT '=== PART 2: Drop old objects ===';
GO

-- 2a. Drop the sync trigger from migration 017
IF EXISTS (SELECT 1 FROM sys.triggers WHERE name = 'trg_extraction_sync')
BEGIN
    DROP TRIGGER trg_extraction_sync;
    PRINT 'Dropped trigger trg_extraction_sync';
END
ELSE
    PRINT 'Trigger trg_extraction_sync does not exist (already dropped)';
GO

-- 2b. Drop fulltext index on document_extractions (must drop before dropping table)
IF EXISTS (
    SELECT 1
    FROM sys.fulltext_indexes fi
    JOIN sys.tables t ON fi.object_id = t.object_id
    WHERE t.name = 'document_extractions'
)
BEGIN
    DROP FULLTEXT INDEX ON document_extractions;
    PRINT 'Dropped fulltext index on document_extractions';
END
GO

-- 2c. Drop the fulltext catalog (will be recreated in PART 5)
IF EXISTS (SELECT 1 FROM sys.fulltext_catalogs WHERE name = 'ftcat_documents')
BEGIN
    DROP FULLTEXT CATALOG ftcat_documents;
    PRINT 'Dropped fulltext catalog ftcat_documents';
END
GO

-- 2d. Drop the document_extractions shadow table from migration 011/017
IF EXISTS (SELECT 1 FROM sys.tables WHERE name = 'document_extractions')
BEGIN
    DROP TABLE document_extractions;
    PRINT 'Dropped table document_extractions';
END
ELSE
    PRINT 'Table document_extractions does not exist (already dropped)';
GO

-- 2e. Drop the old unified output table
IF EXISTS (SELECT 1 FROM sys.tables WHERE name = 'document_step_outputs')
BEGIN
    DROP TABLE document_step_outputs;
    PRINT 'Dropped table document_step_outputs';
END
ELSE
    PRINT 'Table document_step_outputs does not exist (already dropped)';
GO


-- ============================================================================
-- PART 3: Create 1:1 output tables (one row per document)
-- ============================================================================

PRINT '=== PART 3: Create 1:1 output tables ===';
GO

-- 3a. extraction_outputs
IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name = 'extraction_outputs')
BEGIN
    CREATE TABLE extraction_outputs (
        row_key            NVARCHAR(100)    NOT NULL,
        extracted_text     NVARCHAR(MAX)    NULL,
        content_length     INT              NULL,
        extractor_version  NVARCHAR(100)    NULL,
        extraction_meta    NVARCHAR(MAX)    NULL,
        completed_at       DATETIMEOFFSET   NOT NULL DEFAULT SYSDATETIMEOFFSET(),
        CONSTRAINT PK_extraction_outputs PRIMARY KEY (row_key),
        CONSTRAINT FK_extraction_outputs_metadata
            FOREIGN KEY (row_key) REFERENCES document_metadata(row_key)
    );
    PRINT 'Created table extraction_outputs';
END
ELSE
    PRINT 'Table extraction_outputs already exists';
GO

-- 3b. field_extraction_outputs
IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name = 'field_extraction_outputs')
BEGIN
    CREATE TABLE field_extraction_outputs (
        row_key            NVARCHAR(100)    NOT NULL,
        model              NVARCHAR(100)    NULL,
        fields             NVARCHAR(MAX)    NOT NULL,
        stopped            BIT              NOT NULL DEFAULT 0,
        stop_field         NVARCHAR(100)    NULL,
        stop_value         NVARCHAR(500)    NULL,
        input_chars        INT              NULL,
        prompt_tokens      INT              NULL,
        completion_tokens  INT              NULL,
        completed_at       DATETIMEOFFSET   NOT NULL DEFAULT SYSDATETIMEOFFSET(),
        CONSTRAINT PK_field_extraction_outputs PRIMARY KEY (row_key),
        CONSTRAINT FK_field_extraction_outputs_metadata
            FOREIGN KEY (row_key) REFERENCES document_metadata(row_key)
    );
    PRINT 'Created table field_extraction_outputs';
END
ELSE
    PRINT 'Table field_extraction_outputs already exists';
GO

-- 3c. indexing_outputs
IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name = 'indexing_outputs')
BEGIN
    CREATE TABLE indexing_outputs (
        row_key            NVARCHAR(100)    NOT NULL,
        index_name         NVARCHAR(200)    NOT NULL,
        documents_indexed  INT              NOT NULL DEFAULT 0,
        errors             INT              NOT NULL DEFAULT 0,
        total_chunks       INT              NULL,
        documents_built    INT              NULL,
        error_details      NVARCHAR(MAX)    NULL,
        completed_at       DATETIMEOFFSET   NOT NULL DEFAULT SYSDATETIMEOFFSET(),
        CONSTRAINT PK_indexing_outputs PRIMARY KEY (row_key),
        CONSTRAINT FK_indexing_outputs_metadata
            FOREIGN KEY (row_key) REFERENCES document_metadata(row_key)
    );
    PRINT 'Created table indexing_outputs';
END
ELSE
    PRINT 'Table indexing_outputs already exists';
GO


-- ============================================================================
-- PART 4: Create 1:N output tables (per-chunk rows + run metadata)
-- ============================================================================

PRINT '=== PART 4: Create 1:N output tables ===';
GO

-- 4a. chunking_runs (per-document metadata about the chunking run)
IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name = 'chunking_runs')
BEGIN
    CREATE TABLE chunking_runs (
        row_key         NVARCHAR(100)    NOT NULL,
        chunk_count     INT              NOT NULL,
        chunking_mode   NVARCHAR(20)     NOT NULL,
        template        NVARCHAR(MAX)    NULL,
        completed_at    DATETIMEOFFSET   NOT NULL DEFAULT SYSDATETIMEOFFSET(),
        CONSTRAINT PK_chunking_runs PRIMARY KEY (row_key),
        CONSTRAINT FK_chunking_runs_metadata
            FOREIGN KEY (row_key) REFERENCES document_metadata(row_key)
    );
    PRINT 'Created table chunking_runs';
END
ELSE
    PRINT 'Table chunking_runs already exists';
GO

-- 4b. chunking_outputs (one row per chunk)
IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name = 'chunking_outputs')
BEGIN
    CREATE TABLE chunking_outputs (
        row_key         NVARCHAR(100)    NOT NULL,
        chunk_index     INT              NOT NULL,
        id              BIGINT IDENTITY(1,1) NOT NULL,
        content         NVARCHAR(MAX)    NOT NULL,
        chunk_type      NVARCHAR(50)     NULL,
        hierarchy_path  NVARCHAR(200)    NULL,
        depth           INT              NULL,
        start_line      INT              NULL,
        end_line        INT              NULL,
        rule_type       NVARCHAR(50)     NULL,
        pattern_used    NVARCHAR(200)    NULL,
        completed_at    DATETIMEOFFSET   NOT NULL DEFAULT SYSDATETIMEOFFSET(),
        CONSTRAINT PK_chunking_outputs PRIMARY KEY (row_key, chunk_index),
        CONSTRAINT FK_chunking_outputs_metadata
            FOREIGN KEY (row_key) REFERENCES document_metadata(row_key)
            ON DELETE CASCADE,
        CONSTRAINT UQ_chunking_outputs_id UNIQUE (id)
    );
    PRINT 'Created table chunking_outputs';
END
ELSE
    PRINT 'Table chunking_outputs already exists';
GO

-- Index on chunk_type for filtered queries
IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('chunking_outputs') AND name = 'idx_chunking_outputs_chunk_type'
)
BEGIN
    CREATE NONCLUSTERED INDEX idx_chunking_outputs_chunk_type
        ON chunking_outputs (chunk_type);
    PRINT 'Created index idx_chunking_outputs_chunk_type';
END
GO

-- 4c. embedding_runs (per-document embedding run metadata)
IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name = 'embedding_runs')
BEGIN
    CREATE TABLE embedding_runs (
        row_key           NVARCHAR(100)    NOT NULL,
        model             NVARCHAR(100)    NOT NULL,
        dims              INT              NOT NULL,
        total_chunks      INT              NOT NULL,
        embedded_chunks   INT              NOT NULL,
        embed_chunk_types NVARCHAR(MAX)    NULL,
        completed_at      DATETIMEOFFSET   NOT NULL DEFAULT SYSDATETIMEOFFSET(),
        CONSTRAINT PK_embedding_runs PRIMARY KEY (row_key),
        CONSTRAINT FK_embedding_runs_metadata
            FOREIGN KEY (row_key) REFERENCES document_metadata(row_key)
    );
    PRINT 'Created table embedding_runs';
END
ELSE
    PRINT 'Table embedding_runs already exists';
GO

-- 4d. embedding_outputs (one row per embedded chunk)
IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name = 'embedding_outputs')
BEGIN
    CREATE TABLE embedding_outputs (
        row_key         NVARCHAR(100)    NOT NULL,
        chunk_index     INT              NOT NULL,
        vector          VARBINARY(MAX)   NOT NULL,
        completed_at    DATETIMEOFFSET   NOT NULL DEFAULT SYSDATETIMEOFFSET(),
        CONSTRAINT PK_embedding_outputs PRIMARY KEY (row_key, chunk_index),
        CONSTRAINT FK_embedding_outputs_metadata
            FOREIGN KEY (row_key) REFERENCES document_metadata(row_key)
            ON DELETE CASCADE
    );
    PRINT 'Created table embedding_outputs';
END
ELSE
    PRINT 'Table embedding_outputs already exists';
GO

-- 4e. anonymisation_runs (per-document anonymisation run metadata)
IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name = 'anonymisation_runs')
BEGIN
    CREATE TABLE anonymisation_runs (
        row_key                   NVARCHAR(100)    NOT NULL,
        cipher_map                NVARCHAR(MAX)    NULL,
        entity_summary            NVARCHAR(MAX)    NULL,
        total_entities_anonymised INT              NOT NULL DEFAULT 0,
        regex_entities_removed    INT              NOT NULL DEFAULT 0,
        llm_entities_extracted    INT              NOT NULL DEFAULT 0,
        processed_chunk_count     INT              NOT NULL DEFAULT 0,
        total_chunk_count         INT              NOT NULL DEFAULT 0,
        total_prompt_tokens       INT              NULL,
        total_completion_tokens   INT              NULL,
        overlap_chars             INT              NULL,
        model                     NVARCHAR(100)    NULL,
        processing_version        NVARCHAR(20)     NOT NULL,
        completed_at              DATETIMEOFFSET   NOT NULL DEFAULT SYSDATETIMEOFFSET(),
        CONSTRAINT PK_anonymisation_runs PRIMARY KEY (row_key),
        CONSTRAINT FK_anonymisation_runs_metadata
            FOREIGN KEY (row_key) REFERENCES document_metadata(row_key)
    );
    PRINT 'Created table anonymisation_runs';
END
ELSE
    PRINT 'Table anonymisation_runs already exists';
GO

-- 4f. anonymisation_outputs (one row per anonymised chunk)
IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name = 'anonymisation_outputs')
BEGIN
    CREATE TABLE anonymisation_outputs (
        row_key              NVARCHAR(100)    NOT NULL,
        chunk_index          INT              NOT NULL,
        id                   BIGINT IDENTITY(1,1) NOT NULL,
        content              NVARCHAR(MAX)    NOT NULL,
        chunk_type           NVARCHAR(50)     NULL,
        chunk_index_original INT              NULL,
        completed_at         DATETIMEOFFSET   NOT NULL DEFAULT SYSDATETIMEOFFSET(),
        CONSTRAINT PK_anonymisation_outputs PRIMARY KEY (row_key, chunk_index),
        CONSTRAINT FK_anonymisation_outputs_metadata
            FOREIGN KEY (row_key) REFERENCES document_metadata(row_key)
            ON DELETE CASCADE,
        CONSTRAINT UQ_anonymisation_outputs_id UNIQUE (id)
    );
    PRINT 'Created table anonymisation_outputs';
END
ELSE
    PRINT 'Table anonymisation_outputs already exists';
GO

-- Index on chunk_type for filtered queries
IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('anonymisation_outputs') AND name = 'idx_anonymisation_outputs_chunk_type'
)
BEGIN
    CREATE NONCLUSTERED INDEX idx_anonymisation_outputs_chunk_type
        ON anonymisation_outputs (chunk_type);
    PRINT 'Created index idx_anonymisation_outputs_chunk_type';
END
GO


-- ============================================================================
-- PART 5: Recreate fulltext catalog and indexes
-- ============================================================================

PRINT '=== PART 5: Create fulltext catalog and indexes ===';
GO

-- 5a. Recreate the catalog
IF NOT EXISTS (SELECT 1 FROM sys.fulltext_catalogs WHERE name = 'ftcat_documents')
BEGIN
    CREATE FULLTEXT CATALOG ftcat_documents AS DEFAULT;
    PRINT 'Created fulltext catalog ftcat_documents';
END
ELSE
    PRINT 'Fulltext catalog ftcat_documents already exists';
GO

-- 5b. Fulltext index on extraction_outputs.extracted_text
IF NOT EXISTS (
    SELECT 1
    FROM sys.fulltext_indexes fi
    JOIN sys.tables t ON fi.object_id = t.object_id
    WHERE t.name = 'extraction_outputs'
)
BEGIN
    DECLARE @eo_pk NVARCHAR(128);
    SELECT @eo_pk = i.name
    FROM sys.indexes i
    JOIN sys.tables t ON i.object_id = t.object_id
    WHERE t.name = 'extraction_outputs' AND i.is_primary_key = 1;

    IF @eo_pk IS NOT NULL
    BEGIN
        DECLARE @eo_sql NVARCHAR(MAX) = N'
            CREATE FULLTEXT INDEX ON extraction_outputs (
                extracted_text LANGUAGE 0
            )
            KEY INDEX ' + QUOTENAME(@eo_pk) + N'
            ON ftcat_documents
            WITH (CHANGE_TRACKING = AUTO)';
        EXEC sp_executesql @eo_sql;
        PRINT 'Created fulltext index on extraction_outputs.extracted_text';
    END
    ELSE
        PRINT 'ERROR: Could not find primary key index on extraction_outputs';
END
ELSE
    PRINT 'Fulltext index on extraction_outputs already exists';
GO


-- ============================================================================
-- PART 6: Grant SELECT to rule_validator
-- ============================================================================

PRINT '=== PART 6: Grant rule_validator permissions ===';
GO

GRANT SELECT ON extraction_outputs TO rule_validator;
PRINT 'Granted SELECT on extraction_outputs to rule_validator';
GO

GRANT SELECT ON field_extraction_outputs TO rule_validator;
PRINT 'Granted SELECT on field_extraction_outputs to rule_validator';
GO

GRANT SELECT ON indexing_outputs TO rule_validator;
PRINT 'Granted SELECT on indexing_outputs to rule_validator';
GO

GRANT SELECT ON chunking_runs TO rule_validator;
PRINT 'Granted SELECT on chunking_runs to rule_validator';
GO

GRANT SELECT ON chunking_outputs TO rule_validator;
PRINT 'Granted SELECT on chunking_outputs to rule_validator';
GO

GRANT SELECT ON embedding_runs TO rule_validator;
PRINT 'Granted SELECT on embedding_runs to rule_validator';
GO

GRANT SELECT ON embedding_outputs TO rule_validator;
PRINT 'Granted SELECT on embedding_outputs to rule_validator';
GO

GRANT SELECT ON anonymisation_runs TO rule_validator;
PRINT 'Granted SELECT on anonymisation_runs to rule_validator';
GO

GRANT SELECT ON anonymisation_outputs TO rule_validator;
PRINT 'Granted SELECT on anonymisation_outputs to rule_validator';
GO


-- ============================================================================
-- PART 7: Recreate sp_sync_all_rules (fix LEFT JOIN after document_step_outputs dropped)
-- ============================================================================

PRINT '=== PART 7: Recreate sp_sync_all_rules ===';
GO

CREATE OR ALTER PROCEDURE dbo.sp_sync_all_rules
AS
BEGIN
    SET NOCOUNT ON;

    DECLARE @new_queued INT = 0;
    DECLARE @already_done INT = 0;
    DECLARE @cancelled INT = 0;

    -- 1. Disable trigger to prevent cascading enqueue during bulk updates
    BEGIN TRY
        DISABLE TRIGGER trg_step_state_enqueue ON document_step_state;
    END TRY
    BEGIN CATCH
        -- Trigger may not exist yet; continue
        PRINT 'Warning: could not disable trigger trg_step_state_enqueue: ' + ERROR_MESSAGE();
    END CATCH;

    BEGIN TRY

        -- 2. Build desired state from all active rules, priority ASC (last writer = highest priority wins)
        CREATE TABLE #desired_state (
            row_key   NVARCHAR(100)    NOT NULL,
            step_id   NVARCHAR(50)     NOT NULL,
            config    NVARCHAR(MAX)    NULL,
            rule_id   UNIQUEIDENTIFIER NOT NULL,
            enabled   BIT              NOT NULL,
            priority  INT              NOT NULL,
            PRIMARY KEY (row_key, step_id)
        );

        -- 3. Cursor through active rules in priority ASC order (lowest first, highest last = wins)
        DECLARE @cur_rule_id UNIQUEIDENTIFIER;
        DECLARE @cur_where_sql NVARCHAR(MAX);
        DECLARE @cur_priority INT;

        DECLARE rule_cursor CURSOR LOCAL FAST_FORWARD FOR
            SELECT rule_id, where_sql, priority
            FROM pipeline_rules
            WHERE is_active = 1
            ORDER BY priority ASC;

        OPEN rule_cursor;
        FETCH NEXT FROM rule_cursor INTO @cur_rule_id, @cur_where_sql, @cur_priority;

        WHILE @@FETCH_STATUS = 0
        BEGIN
            -- Collect matched row_keys for this rule
            CREATE TABLE #rule_matches (row_key NVARCHAR(100) NOT NULL PRIMARY KEY);

            BEGIN TRY
                EXECUTE AS USER = 'rule_validator';

                DECLARE @match_sql NVARCHAR(MAX);

                -- Detect full SELECT query vs WHERE condition
                IF UPPER(LTRIM(@cur_where_sql)) LIKE 'SELECT%'
                    SET @match_sql = N'INSERT INTO #rule_matches (row_key) ' + @cur_where_sql;
                ELSE
                    SET @match_sql = N'INSERT INTO #rule_matches (row_key) SELECT dm.row_key FROM document_metadata dm LEFT JOIN document_system_state sys ON sys.row_key = dm.row_key LEFT JOIN extraction_outputs eo ON eo.row_key = dm.row_key LEFT JOIN field_extraction_outputs feo ON feo.row_key = dm.row_key LEFT JOIN chunking_runs cr ON cr.row_key = dm.row_key LEFT JOIN embedding_runs er ON er.row_key = dm.row_key LEFT JOIN anonymisation_runs ar ON ar.row_key = dm.row_key LEFT JOIN indexing_outputs io ON io.row_key = dm.row_key WHERE (' + @cur_where_sql + N')';

                EXEC sp_executesql @match_sql;

                REVERT;
            END TRY
            BEGIN CATCH
                BEGIN TRY
                    REVERT;
                END TRY
                BEGIN CATCH
                END CATCH;

                PRINT 'Warning: rule ' + CAST(@cur_rule_id AS NVARCHAR(36)) + ' WHERE clause failed: ' + ERROR_MESSAGE();
                DROP TABLE #rule_matches;
                FETCH NEXT FROM rule_cursor INTO @cur_rule_id, @cur_where_sql, @cur_priority;
                CONTINUE;
            END CATCH;

            -- Cross join matched row_keys with rule steps, MERGE into #desired_state
            -- Higher priority (processed later) overwrites lower priority
            MERGE #desired_state AS tgt
            USING (
                SELECT rm.row_key, prs.step_id, prs.step_config, prs.enabled
                FROM #rule_matches rm
                CROSS JOIN pipeline_rule_steps prs
                WHERE prs.rule_id = @cur_rule_id
            ) AS src
            ON tgt.row_key = src.row_key AND tgt.step_id = src.step_id
            WHEN MATCHED THEN
                UPDATE SET
                    config   = src.step_config,
                    rule_id  = @cur_rule_id,
                    enabled  = src.enabled,
                    priority = @cur_priority
            WHEN NOT MATCHED THEN
                INSERT (row_key, step_id, config, rule_id, enabled, priority)
                VALUES (src.row_key, src.step_id, src.step_config, @cur_rule_id, src.enabled, @cur_priority);

            DROP TABLE #rule_matches;

            FETCH NEXT FROM rule_cursor INTO @cur_rule_id, @cur_where_sql, @cur_priority;
        END;

        CLOSE rule_cursor;
        DEALLOCATE rule_cursor;

        -- 4. INSERT new rows: (row_key, step_id) in #desired_state with enabled=1, NOT in document_step_state
        --    If output already exists in per-step output tables, mark as is_done=1
        INSERT INTO document_step_state (row_key, step_id, should_run, is_done, error, config, stopped, rule_id, queued_at, completed_at)
        SELECT
            ds.row_key,
            ds.step_id,
            1,                                                          -- should_run
            CASE WHEN dso.row_key IS NOT NULL THEN 1 ELSE 0 END,       -- is_done (1 if output exists)
            NULL,                                                       -- error
            ds.config,                                                  -- config
            0,                                                          -- stopped
            ds.rule_id,                                                 -- rule_id
            NULL,                                                       -- queued_at
            CASE WHEN dso.row_key IS NOT NULL THEN dso.completed_at ELSE NULL END  -- completed_at
        FROM #desired_state ds
        LEFT JOIN (
            SELECT row_key, 'extraction' AS step_id, completed_at FROM extraction_outputs
            UNION ALL
            SELECT row_key, 'field_extraction', completed_at FROM field_extraction_outputs
            UNION ALL
            SELECT row_key, 'chunking', completed_at FROM chunking_runs
            UNION ALL
            SELECT row_key, 'embedding', completed_at FROM embedding_runs
            UNION ALL
            SELECT row_key, 'anonymisation', completed_at FROM anonymisation_runs
            UNION ALL
            SELECT row_key, 'indexing', completed_at FROM indexing_outputs
        ) dso ON dso.row_key = ds.row_key AND dso.step_id = ds.step_id
        WHERE ds.enabled = 1
          AND NOT EXISTS (
              SELECT 1 FROM document_step_state dss
              WHERE dss.row_key = ds.row_key AND dss.step_id = ds.step_id
          );

        -- Track total newly inserted rows
        DECLARE @total_inserted INT = @@ROWCOUNT;

        -- Count how many of the newly inserted rows were marked is_done=1
        -- (i.e. they had existing output in per-step output tables).
        -- We only count rows that were just inserted (have rule_id matching #desired_state)
        -- and not rows that pre-existed before this sync.
        SELECT @already_done = COUNT(*)
        FROM document_step_state dss
        INNER JOIN #desired_state ds
            ON dss.row_key = ds.row_key AND dss.step_id = ds.step_id AND dss.rule_id = ds.rule_id
        WHERE ds.enabled = 1
          AND dss.is_done = 1;

        -- 5. UPDATE existing pending rows: where is_done=0, update config and rule_id
        UPDATE dss
        SET dss.config = ds.config,
            dss.rule_id = ds.rule_id,
            dss.should_run = CASE WHEN ds.enabled = 1 THEN 1 ELSE 0 END
        FROM document_step_state dss
        INNER JOIN #desired_state ds
            ON ds.row_key = dss.row_key AND ds.step_id = dss.step_id
        WHERE dss.is_done = 0;

        -- 6. CANCEL orphaned rows: in document_step_state with is_done=0 and NOT in #desired_state
        UPDATE dss
        SET dss.should_run = 0
        FROM document_step_state dss
        WHERE dss.is_done = 0
          AND NOT EXISTS (
              SELECT 1 FROM #desired_state ds
              WHERE ds.row_key = dss.row_key AND ds.step_id = dss.step_id
                AND ds.enabled = 1
          );

        SET @cancelled = @@ROWCOUNT;

        -- 7. Handle enabled=0: if the winning rule says enabled=0, set should_run=0
        UPDATE dss
        SET dss.should_run = 0
        FROM document_step_state dss
        INNER JOIN #desired_state ds
            ON ds.row_key = dss.row_key AND ds.step_id = dss.step_id
        WHERE ds.enabled = 0
          AND dss.is_done = 0;

        -- 8. Batch enqueue: insert into pipeline_queue all rows that are ready
        INSERT INTO pipeline_queue (row_key, step_id)
        SELECT dss.row_key, dss.step_id
        FROM document_step_state dss
        WHERE dss.should_run = 1
          AND dss.is_done = 0
          AND dss.error IS NULL
          AND dss.stopped = 0
          AND dss.queued_at IS NULL
          -- DAG dependency check
          AND NOT EXISTS (
              SELECT 1
              FROM pipeline_step_dependencies dep
              LEFT JOIN document_step_state dep_state
                  ON dep_state.row_key = dss.row_key
                 AND dep_state.step_id = dep.depends_on
              WHERE dep.step_id = dss.step_id
                AND (
                    (dep_state.stopped = 1)
                    OR (dep.is_hard = 1 AND dep_state.row_key IS NOT NULL AND dep_state.is_done = 0)
                    OR (dep.is_hard = 0 AND dep_state.row_key IS NOT NULL AND dep_state.should_run = 1 AND dep_state.is_done = 0)
                )
          )
          -- Not already queued and unprocessed
          AND NOT EXISTS (
              SELECT 1 FROM pipeline_queue pq
              WHERE pq.row_key = dss.row_key AND pq.step_id = dss.step_id AND pq.processed_at IS NULL
          );

        SET @new_queued = @@ROWCOUNT;

        -- 9. Update queued_at on enqueued rows
        UPDATE dss
        SET dss.queued_at = SYSDATETIMEOFFSET()
        FROM document_step_state dss
        INNER JOIN pipeline_queue pq
            ON pq.row_key = dss.row_key AND pq.step_id = dss.step_id
        WHERE dss.queued_at IS NULL
          AND pq.processed_at IS NULL;

        DROP TABLE #desired_state;

        -- 10. Re-enable trigger
        BEGIN TRY
            ENABLE TRIGGER trg_step_state_enqueue ON document_step_state;
        END TRY
        BEGIN CATCH
            PRINT 'Warning: could not re-enable trigger: ' + ERROR_MESSAGE();
        END CATCH;

        -- 11. Best-effort HTTP POST to bridge function
        BEGIN TRY
            DECLARE @response NVARCHAR(MAX);
            DECLARE @url NVARCHAR(MAX) = N'https://REDACTED.azurewebsites.net/api/pipeline-enqueue';
            DECLARE @payload NVARCHAR(MAX) = N'{"source":"sp_sync_all_rules"}';

            EXEC sp_invoke_external_rest_endpoint
                @url     = @url,
                @method  = 'POST',
                @payload = @payload,
                @timeout = 30,
                @response = @response OUTPUT;
        END TRY
        BEGIN CATCH
            DECLARE @http_err NVARCHAR(4000) = ERROR_MESSAGE();
            PRINT 'Warning: HTTP POST to bridge failed: ' + @http_err;
        END CATCH;

    END TRY
    BEGIN CATCH
        -- On any error, ensure trigger is re-enabled and temp tables cleaned up
        BEGIN TRY
            IF OBJECT_ID('tempdb..#desired_state') IS NOT NULL DROP TABLE #desired_state;
            IF OBJECT_ID('tempdb..#rule_matches') IS NOT NULL DROP TABLE #rule_matches;
        END TRY
        BEGIN CATCH
        END CATCH;

        BEGIN TRY
            ENABLE TRIGGER trg_step_state_enqueue ON document_step_state;
        END TRY
        BEGIN CATCH
        END CATCH;

        DECLARE @err_msg NVARCHAR(4000) = ERROR_MESSAGE();
        DECLARE @err_sev INT = ERROR_SEVERITY();
        DECLARE @err_state INT = ERROR_STATE();
        RAISERROR(@err_msg, @err_sev, @err_state);
        RETURN;
    END CATCH;

    PRINT 'sp_sync_all_rules complete: new_queued=' + CAST(@new_queued AS NVARCHAR(20))
        + ', already_done=' + CAST(@already_done AS NVARCHAR(20))
        + ', cancelled=' + CAST(@cancelled AS NVARCHAR(20));

    -- 12. Return result set
    SELECT @new_queued AS new_queued, @already_done AS already_done, @cancelled AS cancelled;
END;
GO

PRINT 'Recreated procedure dbo.sp_sync_all_rules (LEFT JOIN uses per-step output tables)';
GO


-- ============================================================================
-- DONE
-- ============================================================================

PRINT '=== Migration 018 complete: Per-step typed output tables ===';
PRINT '';
PRINT 'Tables created:';
PRINT '  1:1  extraction_outputs, field_extraction_outputs, indexing_outputs';
PRINT '  1:N  chunking_runs + chunking_outputs';
PRINT '  1:N  embedding_runs + embedding_outputs';
PRINT '  1:N  anonymisation_runs + anonymisation_outputs';
PRINT '';
PRINT 'Dropped:';
PRINT '  trigger   trg_extraction_sync';
PRINT '  table     document_extractions';
PRINT '  table     document_step_outputs';
PRINT '';
PRINT 'Recreated:';
PRINT '  procedure sp_sync_all_rules (LEFT JOIN now uses per-step output tables)';
PRINT '';
PRINT 'Fulltext indexes (CHANGE_TRACKING = AUTO, populating in background):';
PRINT '  extraction_outputs.extracted_text';
PRINT '  chunking_outputs.content';
PRINT '  anonymisation_outputs.content';
PRINT '';
PRINT 'Check population status:';
PRINT '  SELECT FULLTEXTCATALOGPROPERTY(''ftcat_documents'', ''PopulateStatus'')';
PRINT '  -- 0 = idle, 1 = full population in progress';
GO
