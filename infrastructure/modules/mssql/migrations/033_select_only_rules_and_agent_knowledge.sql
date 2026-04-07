-- Migration 033: SELECT-only rules + agent knowledge store
--
-- This migration introduces:
--   1. match_sql + rule_sql_mode on rules and rule versions
--   2. a single targeted migration for the "DOCX Extraction Only" rule
--   3. SELECT-only validation/sync/rerun stored procedures
--   4. agent_system_memories + agent_optimization_suggestions with English
--      full-text indexes
--
-- Untouched legacy rules stay in rule_sql_mode = 'legacy_where' and are not
-- executed by sync/rerun. They require manual migration later.

PRINT '=== Migration 033: SELECT-only rules and agent knowledge ===';
GO


-- ============================================================================
-- PART 1: Rule contract columns
-- ============================================================================

PRINT '=== PART 1: Rule contract columns ===';
GO

IF NOT EXISTS (
    SELECT 1
    FROM sys.columns
    WHERE object_id = OBJECT_ID('pipeline_rules') AND name = 'match_sql'
)
BEGIN
    ALTER TABLE pipeline_rules ADD match_sql NVARCHAR(MAX) NULL;
    PRINT 'Added pipeline_rules.match_sql';
END
ELSE
    PRINT 'pipeline_rules.match_sql already exists';
GO

IF NOT EXISTS (
    SELECT 1
    FROM sys.columns
    WHERE object_id = OBJECT_ID('pipeline_rules') AND name = 'rule_sql_mode'
)
BEGIN
    ALTER TABLE pipeline_rules
    ADD rule_sql_mode NVARCHAR(20) NOT NULL
        CONSTRAINT DF_pipeline_rules_rule_sql_mode DEFAULT 'legacy_where' WITH VALUES;
    PRINT 'Added pipeline_rules.rule_sql_mode';
END
ELSE
    PRINT 'pipeline_rules.rule_sql_mode already exists';
GO

IF EXISTS (
    SELECT 1
    FROM sys.columns
    WHERE object_id = OBJECT_ID('pipeline_rules')
      AND name = 'where_sql'
      AND is_nullable = 0
)
BEGIN
    ALTER TABLE pipeline_rules ALTER COLUMN where_sql NVARCHAR(MAX) NULL;
    PRINT 'Altered pipeline_rules.where_sql to NULL';
END
ELSE
    PRINT 'pipeline_rules.where_sql already nullable or missing';
GO

IF NOT EXISTS (
    SELECT 1
    FROM sys.columns
    WHERE object_id = OBJECT_ID('pipeline_rule_versions') AND name = 'match_sql'
)
BEGIN
    ALTER TABLE pipeline_rule_versions ADD match_sql NVARCHAR(MAX) NULL;
    PRINT 'Added pipeline_rule_versions.match_sql';
END
ELSE
    PRINT 'pipeline_rule_versions.match_sql already exists';
GO

IF NOT EXISTS (
    SELECT 1
    FROM sys.columns
    WHERE object_id = OBJECT_ID('pipeline_rule_versions') AND name = 'rule_sql_mode'
)
BEGIN
    ALTER TABLE pipeline_rule_versions
    ADD rule_sql_mode NVARCHAR(20) NOT NULL
        CONSTRAINT DF_pipeline_rule_versions_rule_sql_mode DEFAULT 'legacy_where' WITH VALUES;
    PRINT 'Added pipeline_rule_versions.rule_sql_mode';
END
ELSE
    PRINT 'pipeline_rule_versions.rule_sql_mode already exists';
GO

IF EXISTS (
    SELECT 1
    FROM sys.columns
    WHERE object_id = OBJECT_ID('pipeline_rule_versions')
      AND name = 'where_sql'
      AND is_nullable = 0
)
BEGIN
    ALTER TABLE pipeline_rule_versions ALTER COLUMN where_sql NVARCHAR(MAX) NULL;
    PRINT 'Altered pipeline_rule_versions.where_sql to NULL';
END
ELSE
    PRINT 'pipeline_rule_versions.where_sql already nullable or missing';
GO


-- ============================================================================
-- PART 2: Migrate the DOCX extraction rule only
-- ============================================================================

PRINT '=== PART 2: Migrate DOCX Extraction Only rule ===';
GO

DECLARE @docx_rule_id UNIQUEIDENTIFIER;

;WITH candidate_rules AS (
    SELECT r.rule_id
    FROM pipeline_rules r
    INNER JOIN (
        SELECT
            prs.rule_id,
            COUNT(*) AS step_count,
            SUM(CASE WHEN prs.step_id = 'extraction' AND prs.enabled = 1 THEN 1 ELSE 0 END) AS extraction_enabled
        FROM pipeline_rule_steps prs
        GROUP BY prs.rule_id
    ) s ON s.rule_id = r.rule_id
    WHERE LOWER(LTRIM(RTRIM(ISNULL(r.name, '')))) = 'docx extraction only'
      AND LOWER(LTRIM(RTRIM(ISNULL(r.where_sql, '')))) = 'extension = ''docx'''
      AND s.step_count = 1
      AND s.extraction_enabled = 1
)
SELECT
    @docx_rule_id =
        CASE WHEN COUNT(*) = 1 THEN MAX(rule_id) ELSE NULL END
FROM candidate_rules;

IF @docx_rule_id IS NULL
BEGIN
    THROW 50001, 'Expected exactly one DOCX Extraction Only rule to migrate, but found zero or multiple matches.', 1;
END;

UPDATE pipeline_rules
SET
    match_sql = N'SELECT dm.row_key FROM document_metadata dm WHERE dm.extension = ''docx''',
    rule_sql_mode = N'select_v1'
WHERE rule_id = @docx_rule_id;

UPDATE pipeline_rule_versions
SET
    match_sql = N'SELECT dm.row_key FROM document_metadata dm WHERE dm.extension = ''docx''',
    rule_sql_mode = N'select_v1'
WHERE rule_id = @docx_rule_id;

PRINT 'Migrated DOCX Extraction Only rule to select_v1';
GO


-- ============================================================================
-- PART 3: SELECT-only validation proc
-- ============================================================================

PRINT '=== PART 3: Create sp_validate_match_sql ===';
GO

CREATE OR ALTER PROCEDURE dbo.sp_validate_match_sql
    @match_sql NVARCHAR(MAX)
AS
BEGIN
    SET NOCOUNT ON;

    DECLARE @valid BIT = 0;
    DECLARE @error NVARCHAR(MAX) = NULL;
    DECLARE @matched_count INT = 0;
    DECLARE @sql NVARCHAR(MAX);

    BEGIN TRY
        EXECUTE AS USER = 'rule_validator';

        SET @sql = N'SET PARSEONLY ON; ' + @match_sql + N'; SET PARSEONLY OFF;';

        BEGIN TRY
            EXEC sp_executesql @sql;
            SET @valid = 1;
        END TRY
        BEGIN CATCH
            SET @valid = 0;
            SET @error = ERROR_MESSAGE();
        END CATCH;

        IF @valid = 1
        BEGIN
            BEGIN TRY
                CREATE TABLE #matched_docs (row_key NVARCHAR(100) NOT NULL);

                INSERT INTO #matched_docs (row_key)
                EXEC sp_executesql @match_sql;

                SELECT @matched_count = COUNT(DISTINCT row_key) FROM #matched_docs;
            END TRY
            BEGIN CATCH
                SET @valid = 0;
                SET @error = ERROR_MESSAGE();
                SET @matched_count = 0;
            END CATCH;
        END;

        REVERT;
    END TRY
    BEGIN CATCH
        BEGIN TRY
            REVERT;
        END TRY
        BEGIN CATCH
        END CATCH;

        SET @valid = 0;
        SET @error = ERROR_MESSAGE();
    END CATCH;

    SELECT @valid AS valid, @error AS error, @matched_count AS matched_count;
END;
GO

PRINT 'Created sp_validate_match_sql';
GO


-- ============================================================================
-- PART 4: SELECT-only sync proc
-- ============================================================================

PRINT '=== PART 4: Recreate sp_sync_all_rules ===';
GO

CREATE OR ALTER PROCEDURE dbo.sp_sync_all_rules
AS
BEGIN
    SET NOCOUNT ON;

    DECLARE @new_queued INT = 0;
    DECLARE @already_done INT = 0;
    DECLARE @cancelled INT = 0;

    BEGIN TRY
        DISABLE TRIGGER trg_step_state_enqueue ON document_step_state;
    END TRY
    BEGIN CATCH
        PRINT 'Warning: could not disable trigger trg_step_state_enqueue: ' + ERROR_MESSAGE();
    END CATCH;

    BEGIN TRY
        CREATE TABLE #desired_state (
            row_key   NVARCHAR(100)    NOT NULL,
            step_id   NVARCHAR(50)     NOT NULL,
            config    NVARCHAR(MAX)    NULL,
            rule_id   UNIQUEIDENTIFIER NOT NULL,
            enabled   BIT              NOT NULL,
            priority  INT              NOT NULL,
            PRIMARY KEY (row_key, step_id)
        );

        DECLARE @cur_rule_id UNIQUEIDENTIFIER;
        DECLARE @cur_match_sql NVARCHAR(MAX);
        DECLARE @cur_priority INT;

        DECLARE rule_cursor CURSOR LOCAL FAST_FORWARD FOR
            SELECT rule_id, match_sql, priority
            FROM pipeline_rules
            WHERE is_active = 1
              AND rule_sql_mode = 'select_v1'
              AND match_sql IS NOT NULL
            ORDER BY priority ASC;

        OPEN rule_cursor;
        FETCH NEXT FROM rule_cursor INTO @cur_rule_id, @cur_match_sql, @cur_priority;

        WHILE @@FETCH_STATUS = 0
        BEGIN
            CREATE TABLE #rule_match_rows (row_key NVARCHAR(100) NOT NULL);
            CREATE TABLE #rule_matches (row_key NVARCHAR(100) NOT NULL PRIMARY KEY);

            BEGIN TRY
                EXECUTE AS USER = 'rule_validator';

                INSERT INTO #rule_match_rows (row_key)
                EXEC sp_executesql @cur_match_sql;

                REVERT;
            END TRY
            BEGIN CATCH
                BEGIN TRY
                    REVERT;
                END TRY
                BEGIN CATCH
                END CATCH;

                PRINT 'Warning: rule ' + CAST(@cur_rule_id AS NVARCHAR(36)) + ' match_sql failed: ' + ERROR_MESSAGE();
                DROP TABLE #rule_match_rows;
                DROP TABLE #rule_matches;
                FETCH NEXT FROM rule_cursor INTO @cur_rule_id, @cur_match_sql, @cur_priority;
                CONTINUE;
            END CATCH;

            INSERT INTO #rule_matches (row_key)
            SELECT DISTINCT row_key
            FROM #rule_match_rows
            WHERE row_key IS NOT NULL;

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

            DROP TABLE #rule_match_rows;
            DROP TABLE #rule_matches;

            FETCH NEXT FROM rule_cursor INTO @cur_rule_id, @cur_match_sql, @cur_priority;
        END;

        CLOSE rule_cursor;
        DEALLOCATE rule_cursor;

        INSERT INTO document_step_state (row_key, step_id, should_run, is_done, error, config, stopped, rule_id, queued_at, completed_at)
        SELECT
            ds.row_key,
            ds.step_id,
            1,
            CASE WHEN dso.row_key IS NOT NULL THEN 1 ELSE 0 END,
            NULL,
            ds.config,
            0,
            ds.rule_id,
            NULL,
            CASE WHEN dso.row_key IS NOT NULL THEN dso.completed_at ELSE NULL END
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

        SELECT @already_done = COUNT(*)
        FROM document_step_state dss
        INNER JOIN #desired_state ds
            ON dss.row_key = ds.row_key AND dss.step_id = ds.step_id AND dss.rule_id = ds.rule_id
        WHERE ds.enabled = 1
          AND dss.is_done = 1;

        UPDATE dss
        SET dss.config = ds.config,
            dss.rule_id = ds.rule_id,
            dss.should_run = CASE WHEN ds.enabled = 1 THEN 1 ELSE 0 END
        FROM document_step_state dss
        INNER JOIN #desired_state ds
            ON ds.row_key = dss.row_key AND ds.step_id = dss.step_id
        WHERE dss.is_done = 0;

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

        UPDATE dss
        SET dss.should_run = 0
        FROM document_step_state dss
        INNER JOIN #desired_state ds
            ON ds.row_key = dss.row_key AND ds.step_id = dss.step_id
        WHERE ds.enabled = 0
          AND dss.is_done = 0;

        INSERT INTO pipeline_queue (row_key, step_id)
        SELECT dss.row_key, dss.step_id
        FROM document_step_state dss
        WHERE dss.should_run = 1
          AND dss.is_done = 0
          AND dss.error IS NULL
          AND dss.stopped = 0
          AND dss.queued_at IS NULL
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
          AND NOT EXISTS (
              SELECT 1 FROM pipeline_queue pq
              WHERE pq.row_key = dss.row_key AND pq.step_id = dss.step_id AND pq.processed_at IS NULL
          );

        SET @new_queued = @@ROWCOUNT;

        UPDATE dss
        SET dss.queued_at = SYSDATETIMEOFFSET()
        FROM document_step_state dss
        INNER JOIN pipeline_queue pq
            ON pq.row_key = dss.row_key AND pq.step_id = dss.step_id
        WHERE dss.queued_at IS NULL
          AND pq.processed_at IS NULL;

        DROP TABLE #desired_state;

        BEGIN TRY
            ENABLE TRIGGER trg_step_state_enqueue ON document_step_state;
        END TRY
        BEGIN CATCH
            PRINT 'Warning: could not re-enable trigger: ' + ERROR_MESSAGE();
        END CATCH;

        BEGIN TRY
            DECLARE @response NVARCHAR(MAX);
            EXEC sp_invoke_external_rest_endpoint
                @url        = N'https://REDACTED.queue.core.windows.net/bridge-signal/messages',
                @method     = 'POST',
                @headers    = N'{"content-type":"application/xml","x-ms-version":"2020-04-08","accept":"application/xml"}',
                @payload    = N'<QueueMessage><MessageText></MessageText></QueueMessage>',
                @timeout    = 2,
                @credential = [https://REDACTED.queue.core.windows.net],
                @response   = @response OUTPUT;
        END TRY
        BEGIN CATCH
            DECLARE @http_err NVARCHAR(4000) = ERROR_MESSAGE();
            PRINT 'Warning: queue write failed: ' + @http_err;
        END CATCH;

    END TRY
    BEGIN CATCH
        BEGIN TRY
            IF OBJECT_ID('tempdb..#desired_state') IS NOT NULL DROP TABLE #desired_state;
            IF OBJECT_ID('tempdb..#rule_match_rows') IS NOT NULL DROP TABLE #rule_match_rows;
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

    SELECT @new_queued AS new_queued, @already_done AS already_done, @cancelled AS cancelled;
END;
GO

PRINT 'Recreated sp_sync_all_rules for select_v1 rules';
GO


-- ============================================================================
-- PART 5: SELECT-only rerun proc
-- ============================================================================

PRINT '=== PART 5: Recreate sp_rerun_steps ===';
GO

CREATE OR ALTER PROCEDURE dbo.sp_rerun_steps
    @rule_id       UNIQUEIDENTIFIER,
    @step_ids_csv  NVARCHAR(MAX)
AS
BEGIN
    SET NOCOUNT ON;

    DECLARE @reset_count INT = 0;

    CREATE TABLE #selected_steps (step_id NVARCHAR(50) NOT NULL PRIMARY KEY);

    INSERT INTO #selected_steps (step_id)
    SELECT LTRIM(RTRIM(value))
    FROM STRING_SPLIT(@step_ids_csv, ',')
    WHERE LTRIM(RTRIM(value)) <> '';

    DECLARE @match_sql NVARCHAR(MAX);
    DECLARE @rule_sql_mode NVARCHAR(20);
    SELECT
        @match_sql = match_sql,
        @rule_sql_mode = rule_sql_mode
    FROM pipeline_rules
    WHERE rule_id = @rule_id;

    IF @rule_sql_mode IS NULL
    BEGIN
        DROP TABLE #selected_steps;
        DECLARE @rule_id_str NVARCHAR(36) = CAST(@rule_id AS NVARCHAR(36));
        RAISERROR('Rule not found: %s', 16, 1, @rule_id_str);
        RETURN;
    END;

    IF @rule_sql_mode <> 'select_v1' OR @match_sql IS NULL
    BEGIN
        DROP TABLE #selected_steps;
        RAISERROR('This rule is still in legacy_where mode and requires manual migration before rerun is allowed.', 16, 1);
        RETURN;
    END;

    CREATE TABLE #matched_rows (row_key NVARCHAR(100) NOT NULL);
    CREATE TABLE #matched_docs (row_key NVARCHAR(100) NOT NULL PRIMARY KEY);

    BEGIN TRY
        EXECUTE AS USER = 'rule_validator';

        INSERT INTO #matched_rows (row_key)
        EXEC sp_executesql @match_sql;

        REVERT;
    END TRY
    BEGIN CATCH
        BEGIN TRY
            REVERT;
        END TRY
        BEGIN CATCH
        END CATCH;

        DECLARE @val_err NVARCHAR(4000) = ERROR_MESSAGE();
        DROP TABLE #selected_steps;
        DROP TABLE #matched_rows;
        DROP TABLE #matched_docs;
        RAISERROR('Rule match_sql failed: %s', 16, 1, @val_err);
        RETURN;
    END CATCH;

    INSERT INTO #matched_docs (row_key)
    SELECT DISTINCT row_key
    FROM #matched_rows
    WHERE row_key IS NOT NULL;

    CREATE TABLE #all_steps (step_id NVARCHAR(50) NOT NULL PRIMARY KEY);

    ;WITH downstream_cte AS (
        SELECT step_id FROM #selected_steps
        UNION ALL
        SELECT dep.step_id
        FROM pipeline_step_dependencies dep
        INNER JOIN downstream_cte dc ON dep.depends_on = dc.step_id
    )
    INSERT INTO #all_steps (step_id)
    SELECT DISTINCT step_id FROM downstream_cte;

    BEGIN TRY
        DISABLE TRIGGER trg_step_state_enqueue ON document_step_state;
    END TRY
    BEGIN CATCH
        PRINT 'Warning: could not disable trigger: ' + ERROR_MESSAGE();
    END CATCH;

    BEGIN TRY
        UPDATE dss
        SET dss.is_done = 0,
            dss.error = NULL,
            dss.completed_at = NULL,
            dss.queued_at = NULL,
            dss.should_run = 1
        FROM document_step_state dss
        INNER JOIN #matched_docs md ON md.row_key = dss.row_key
        INNER JOIN #all_steps ast ON ast.step_id = dss.step_id;

        SET @reset_count = @@ROWCOUNT;

        INSERT INTO pipeline_queue (row_key, step_id)
        SELECT dss.row_key, dss.step_id
        FROM document_step_state dss
        INNER JOIN #matched_docs md ON md.row_key = dss.row_key
        INNER JOIN #all_steps ast ON ast.step_id = dss.step_id
        WHERE dss.should_run = 1
          AND dss.is_done = 0
          AND dss.error IS NULL
          AND dss.stopped = 0
          AND dss.queued_at IS NULL
          AND NOT EXISTS (
              SELECT 1
              FROM pipeline_step_dependencies dep
              LEFT JOIN document_step_state dep_state
                  ON dep_state.row_key = dss.row_key
                 AND dep_state.step_id = dep.depends_on
                 AND dep_state.rule_id = dss.rule_id
              WHERE dep.step_id = dss.step_id
                AND (
                    (dep_state.stopped = 1)
                    OR (dep.is_hard = 1 AND dep_state.row_key IS NOT NULL AND dep_state.is_done = 0)
                    OR (dep.is_hard = 0 AND dep_state.row_key IS NOT NULL AND dep_state.should_run = 1 AND dep_state.is_done = 0)
                )
          )
          AND NOT EXISTS (
              SELECT 1 FROM pipeline_queue pq
              WHERE pq.row_key = dss.row_key AND pq.step_id = dss.step_id AND pq.processed_at IS NULL
          );

        UPDATE dss
        SET dss.queued_at = SYSDATETIMEOFFSET()
        FROM document_step_state dss
        INNER JOIN #matched_docs md ON md.row_key = dss.row_key
        INNER JOIN #all_steps ast ON ast.step_id = dss.step_id
        INNER JOIN pipeline_queue pq
            ON pq.row_key = dss.row_key AND pq.step_id = dss.step_id
        WHERE dss.queued_at IS NULL
          AND pq.processed_at IS NULL;

        DROP TABLE #selected_steps;
        DROP TABLE #matched_rows;
        DROP TABLE #matched_docs;
        DROP TABLE #all_steps;

        BEGIN TRY
            ENABLE TRIGGER trg_step_state_enqueue ON document_step_state;
        END TRY
        BEGIN CATCH
            PRINT 'Warning: could not re-enable trigger: ' + ERROR_MESSAGE();
        END CATCH;

        BEGIN TRY
            DECLARE @response NVARCHAR(MAX);
            EXEC sp_invoke_external_rest_endpoint
                @url        = N'https://REDACTED.queue.core.windows.net/bridge-signal/messages',
                @method     = 'POST',
                @headers    = N'{"content-type":"application/xml","x-ms-version":"2020-04-08","accept":"application/xml"}',
                @payload    = N'<QueueMessage><MessageText></MessageText></QueueMessage>',
                @timeout    = 2,
                @credential = [https://REDACTED.queue.core.windows.net],
                @response   = @response OUTPUT;
        END TRY
        BEGIN CATCH
            DECLARE @http_err NVARCHAR(4000) = ERROR_MESSAGE();
            PRINT 'Warning: queue write failed: ' + @http_err;
        END CATCH;

    END TRY
    BEGIN CATCH
        BEGIN TRY
            IF OBJECT_ID('tempdb..#selected_steps') IS NOT NULL DROP TABLE #selected_steps;
            IF OBJECT_ID('tempdb..#matched_rows') IS NOT NULL DROP TABLE #matched_rows;
            IF OBJECT_ID('tempdb..#matched_docs') IS NOT NULL DROP TABLE #matched_docs;
            IF OBJECT_ID('tempdb..#all_steps') IS NOT NULL DROP TABLE #all_steps;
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

    SELECT @reset_count AS reset_count;
END;
GO

PRINT 'Recreated sp_rerun_steps for select_v1 rules';
GO


-- ============================================================================
-- PART 6: Agent knowledge tables
-- ============================================================================

PRINT '=== PART 6: Agent knowledge tables ===';
GO

IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name = 'agent_system_memories')
BEGIN
    CREATE TABLE agent_system_memories (
        memory_id    BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        title        NVARCHAR(200) NOT NULL,
        body         NVARCHAR(MAX) NOT NULL,
        rule_id      UNIQUEIDENTIFIER NULL,
        status       NVARCHAR(50) NOT NULL CONSTRAINT DF_agent_system_memories_status DEFAULT 'active',
        created_at   DATETIMEOFFSET NOT NULL CONSTRAINT DF_agent_system_memories_created_at DEFAULT SYSDATETIMEOFFSET(),
        updated_at   DATETIMEOFFSET NOT NULL CONSTRAINT DF_agent_system_memories_updated_at DEFAULT SYSDATETIMEOFFSET(),
        CONSTRAINT fk_agent_system_memories_rule
            FOREIGN KEY (rule_id) REFERENCES pipeline_rules(rule_id) ON DELETE SET NULL
    );
    PRINT 'Created agent_system_memories';
END
ELSE
    PRINT 'agent_system_memories already exists';
GO

IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name = 'agent_optimization_suggestions')
BEGIN
    CREATE TABLE agent_optimization_suggestions (
        suggestion_id BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        title         NVARCHAR(200) NOT NULL,
        problem       NVARCHAR(MAX) NOT NULL,
        suggestion    NVARCHAR(MAX) NOT NULL,
        rule_id       UNIQUEIDENTIFIER NULL,
        status        NVARCHAR(50) NOT NULL CONSTRAINT DF_agent_optimization_suggestions_status DEFAULT 'open',
        created_at    DATETIMEOFFSET NOT NULL CONSTRAINT DF_agent_optimization_suggestions_created_at DEFAULT SYSDATETIMEOFFSET(),
        updated_at    DATETIMEOFFSET NOT NULL CONSTRAINT DF_agent_optimization_suggestions_updated_at DEFAULT SYSDATETIMEOFFSET(),
        CONSTRAINT fk_agent_optimization_suggestions_rule
            FOREIGN KEY (rule_id) REFERENCES pipeline_rules(rule_id) ON DELETE SET NULL
    );
    PRINT 'Created agent_optimization_suggestions';
END
ELSE
    PRINT 'agent_optimization_suggestions already exists';
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('agent_system_memories') AND name = 'idx_agent_system_memories_rule_status'
)
BEGIN
    CREATE INDEX idx_agent_system_memories_rule_status
    ON agent_system_memories (rule_id, status, updated_at DESC);
    PRINT 'Created idx_agent_system_memories_rule_status';
END
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('agent_optimization_suggestions') AND name = 'idx_agent_optimization_suggestions_rule_status'
)
BEGIN
    CREATE INDEX idx_agent_optimization_suggestions_rule_status
    ON agent_optimization_suggestions (rule_id, status, updated_at DESC);
    PRINT 'Created idx_agent_optimization_suggestions_rule_status';
END
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('agent_system_memories') AND name = 'ux_agent_system_memories_memory_id'
)
BEGIN
    CREATE UNIQUE INDEX ux_agent_system_memories_memory_id
    ON agent_system_memories (memory_id);
    PRINT 'Created ux_agent_system_memories_memory_id';
END
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('agent_optimization_suggestions') AND name = 'ux_agent_optimization_suggestions_suggestion_id'
)
BEGIN
    CREATE UNIQUE INDEX ux_agent_optimization_suggestions_suggestion_id
    ON agent_optimization_suggestions (suggestion_id);
    PRINT 'Created ux_agent_optimization_suggestions_suggestion_id';
END
GO

IF NOT EXISTS (SELECT 1 FROM sys.fulltext_catalogs WHERE name = 'ftcat_documents')
BEGIN
    CREATE FULLTEXT CATALOG ftcat_documents AS DEFAULT;
    PRINT 'Created ftcat_documents fulltext catalog';
END
ELSE
    PRINT 'ftcat_documents fulltext catalog already exists';
GO

IF NOT EXISTS (
    SELECT 1
    FROM sys.fulltext_indexes
    WHERE object_id = OBJECT_ID('agent_system_memories')
)
BEGIN
    CREATE FULLTEXT INDEX ON agent_system_memories (
        title LANGUAGE 1033,
        body LANGUAGE 1033
    )
    KEY INDEX ux_agent_system_memories_memory_id
    ON ftcat_documents
    WITH CHANGE_TRACKING AUTO;
    PRINT 'Created fulltext index on agent_system_memories';
END
ELSE
    PRINT 'Fulltext index on agent_system_memories already exists';
GO

IF NOT EXISTS (
    SELECT 1
    FROM sys.fulltext_indexes
    WHERE object_id = OBJECT_ID('agent_optimization_suggestions')
)
BEGIN
    CREATE FULLTEXT INDEX ON agent_optimization_suggestions (
        title LANGUAGE 1033,
        problem LANGUAGE 1033,
        suggestion LANGUAGE 1033
    )
    KEY INDEX ux_agent_optimization_suggestions_suggestion_id
    ON ftcat_documents
    WITH CHANGE_TRACKING AUTO;
    PRINT 'Created fulltext index on agent_optimization_suggestions';
END
ELSE
    PRINT 'Fulltext index on agent_optimization_suggestions already exists';
GO


-- ============================================================================
-- PART 7: Seed core memories
-- ============================================================================

PRINT '=== PART 7: Seed core agent memories ===';
GO

IF NOT EXISTS (
    SELECT 1 FROM agent_system_memories
    WHERE title = 'Select-only rule contract'
)
BEGIN
    INSERT INTO agent_system_memories (title, body, status)
    VALUES (
        'Select-only rule contract',
        'Rules now use match_sql. Write a full SELECT or WITH query that returns one row_key column. The runtime consumes DISTINCT row_key values from that query.',
        'active'
    );
    PRINT 'Seeded memory: Select-only rule contract';
END
GO

IF NOT EXISTS (
    SELECT 1 FROM agent_system_memories
    WHERE title = 'Latest version pattern'
)
BEGIN
    INSERT INTO agent_system_memories (title, body, status)
    VALUES (
        'Latest version pattern',
        'Use ROW_NUMBER() OVER (PARTITION BY doc_base_key ORDER BY ISNULL(doc_version_num, -1) DESC, modify_date DESC, row_key DESC) and keep rn = 1 when you want only the newest document version.',
        'active'
    );
    PRINT 'Seeded memory: Latest version pattern';
END
GO

IF NOT EXISTS (
    SELECT 1 FROM agent_system_memories
    WHERE title = 'Duplicate upload collapse pattern'
)
BEGIN
    INSERT INTO agent_system_memories (title, body, status)
    VALUES (
        'Duplicate upload collapse pattern',
        'If the same document is uploaded multiple times, run a second ROW_NUMBER() partitioned by normalized filename plus content_length after the main filter and keep rn = 1.',
        'active'
    );
    PRINT 'Seeded memory: Duplicate upload collapse pattern';
END
GO

IF NOT EXISTS (
    SELECT 1 FROM agent_system_memories
    WHERE title = 'CROSS APPLY helper-field pattern'
)
BEGIN
    INSERT INTO agent_system_memories (title, body, status)
    VALUES (
        'CROSS APPLY helper-field pattern',
        'Use CROSS APPLY to compute helper values like head500, head1500, or normalized filename once, then reuse them throughout the query instead of recalculating them many times.',
        'active'
    );
    PRINT 'Seeded memory: CROSS APPLY helper-field pattern';
END
GO


PRINT '=== Migration 033 complete ===';
GO
