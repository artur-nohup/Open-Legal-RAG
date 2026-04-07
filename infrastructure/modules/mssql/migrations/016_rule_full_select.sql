-- Migration 016: Support full SELECT queries in where_sql
--
-- Extends the rule system to accept two forms of where_sql:
--   1. WHERE condition (traditional): extension = '.docx'
--   2. Full SELECT query returning row_key: SELECT TOP 500 row_key FROM document_metadata WHERE extension = '.docx' ORDER BY row_key
--
-- Detection: if LTRIM(@where_sql) starts with 'SELECT' (case-insensitive),
-- treat as a full query. Otherwise, wrap in the traditional WHERE clause pattern.
--
-- Objects updated (CREATE OR ALTER):
--   - sp_validate_where_sql
--   - sp_sync_all_rules
--   - sp_rerun_steps
--
-- Run: sqlcmd -S REDACTED.database.windows.net -d datamanager \
--             -U REDACTED -P '...' -i 016_rule_full_select.sql


-- ============================================================================
-- PART 1: sp_validate_where_sql — support full SELECT queries
-- ============================================================================

PRINT '=== PART 1: Update sp_validate_where_sql ===';
GO

CREATE OR ALTER PROCEDURE dbo.sp_validate_where_sql
    @where_sql NVARCHAR(MAX)
AS
BEGIN
    SET NOCOUNT ON;

    DECLARE @valid BIT = 0;
    DECLARE @error NVARCHAR(MAX) = NULL;
    DECLARE @matched_count INT = 0;
    DECLARE @sql NVARCHAR(MAX);
    DECLARE @is_full_select BIT = 0;

    -- Detect full SELECT query vs WHERE condition
    IF UPPER(LTRIM(@where_sql)) LIKE 'SELECT%'
        SET @is_full_select = 1;

    -- Phase 1: syntax validation using PARSEONLY under restricted user
    BEGIN TRY
        EXECUTE AS USER = 'rule_validator';

        IF @is_full_select = 1
            SET @sql = N'SET PARSEONLY ON; ' + @where_sql + N'; SET PARSEONLY OFF;';
        ELSE
            SET @sql = N'SET PARSEONLY ON; SELECT dm.row_key FROM document_metadata dm LEFT JOIN document_system_state sys ON sys.row_key = dm.row_key LEFT JOIN extraction_outputs eo ON eo.row_key = dm.row_key LEFT JOIN field_extraction_outputs feo ON feo.row_key = dm.row_key LEFT JOIN chunking_runs cr ON cr.row_key = dm.row_key LEFT JOIN embedding_runs er ON er.row_key = dm.row_key LEFT JOIN anonymisation_runs ar ON ar.row_key = dm.row_key LEFT JOIN indexing_outputs io ON io.row_key = dm.row_key WHERE (' + @where_sql + N'); SET PARSEONLY OFF;';

        BEGIN TRY
            EXEC sp_executesql @sql;
            SET @valid = 1;
        END TRY
        BEGIN CATCH
            SET @valid = 0;
            SET @error = ERROR_MESSAGE();
        END CATCH;

        -- Phase 2: if syntax is valid, run the actual count
        IF @valid = 1
        BEGIN
            BEGIN TRY
                IF @is_full_select = 1
                    SET @sql = N'SELECT @cnt = COUNT(*) FROM (' + @where_sql + N') AS _q';
                ELSE
                    SET @sql = N'SELECT @cnt = COUNT(*) FROM document_metadata dm LEFT JOIN document_system_state sys ON sys.row_key = dm.row_key LEFT JOIN extraction_outputs eo ON eo.row_key = dm.row_key LEFT JOIN field_extraction_outputs feo ON feo.row_key = dm.row_key LEFT JOIN chunking_runs cr ON cr.row_key = dm.row_key LEFT JOIN embedding_runs er ON er.row_key = dm.row_key LEFT JOIN anonymisation_runs ar ON ar.row_key = dm.row_key LEFT JOIN indexing_outputs io ON io.row_key = dm.row_key WHERE (' + @where_sql + N')';

                EXEC sp_executesql @sql, N'@cnt INT OUTPUT', @cnt = @matched_count OUTPUT;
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
        -- Ensure REVERT happens even on unexpected errors
        BEGIN TRY
            REVERT;
        END TRY
        BEGIN CATCH
            -- Already reverted or never impersonated
        END CATCH;

        SET @valid = 0;
        SET @error = ERROR_MESSAGE();
    END CATCH;

    SELECT @valid AS valid, @error AS error, @matched_count AS matched_count;
END;
GO

PRINT 'Updated procedure dbo.sp_validate_where_sql (full SELECT support)';
GO


-- ============================================================================
-- PART 2: sp_sync_all_rules — support full SELECT queries
-- ============================================================================

PRINT '=== PART 2: Update sp_sync_all_rules ===';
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
        --    If output already exists in document_step_outputs, mark as is_done=1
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
        LEFT JOIN document_step_outputs dso
            ON dso.row_key = ds.row_key AND dso.step_id = ds.step_id
        WHERE ds.enabled = 1
          AND NOT EXISTS (
              SELECT 1 FROM document_step_state dss
              WHERE dss.row_key = ds.row_key AND dss.step_id = ds.step_id
          );

        -- Track total newly inserted rows
        DECLARE @total_inserted INT = @@ROWCOUNT;

        -- Count how many of the newly inserted rows were marked is_done=1
        -- (i.e. they had existing output in document_step_outputs).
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

PRINT 'Updated procedure dbo.sp_sync_all_rules (full SELECT support)';
GO


-- ============================================================================
-- PART 3: sp_rerun_steps — support full SELECT queries
-- ============================================================================

PRINT '=== PART 3: Update sp_rerun_steps ===';
GO

CREATE OR ALTER PROCEDURE dbo.sp_rerun_steps
    @rule_id       UNIQUEIDENTIFIER,
    @step_ids_csv  NVARCHAR(MAX)
AS
BEGIN
    SET NOCOUNT ON;

    DECLARE @reset_count INT = 0;

    -- 1. Parse @step_ids_csv into a table
    CREATE TABLE #selected_steps (step_id NVARCHAR(50) NOT NULL PRIMARY KEY);

    INSERT INTO #selected_steps (step_id)
    SELECT LTRIM(RTRIM(value))
    FROM STRING_SPLIT(@step_ids_csv, ',')
    WHERE LTRIM(RTRIM(value)) <> '';

    -- 2. Validate rule exists
    DECLARE @where_sql NVARCHAR(MAX);
    SELECT @where_sql = where_sql
    FROM pipeline_rules
    WHERE rule_id = @rule_id;

    IF @where_sql IS NULL
    BEGIN
        DROP TABLE #selected_steps;
        DECLARE @rule_id_str NVARCHAR(36) = CAST(@rule_id AS NVARCHAR(36));
        RAISERROR('Rule not found: %s', 16, 1, @rule_id_str);
        RETURN;
    END;

    -- 3. Find documents matched by this rule's where_sql
    CREATE TABLE #matched_docs (row_key NVARCHAR(100) NOT NULL PRIMARY KEY);

    BEGIN TRY
        EXECUTE AS USER = 'rule_validator';

        DECLARE @match_sql NVARCHAR(MAX);

        -- Detect full SELECT query vs WHERE condition
        IF UPPER(LTRIM(@where_sql)) LIKE 'SELECT%'
            SET @match_sql = N'INSERT INTO #matched_docs (row_key) ' + @where_sql;
        ELSE
            SET @match_sql = N'INSERT INTO #matched_docs (row_key) SELECT dm.row_key FROM document_metadata dm LEFT JOIN document_system_state sys ON sys.row_key = dm.row_key LEFT JOIN extraction_outputs eo ON eo.row_key = dm.row_key LEFT JOIN field_extraction_outputs feo ON feo.row_key = dm.row_key LEFT JOIN chunking_runs cr ON cr.row_key = dm.row_key LEFT JOIN embedding_runs er ON er.row_key = dm.row_key LEFT JOIN anonymisation_runs ar ON ar.row_key = dm.row_key LEFT JOIN indexing_outputs io ON io.row_key = dm.row_key WHERE (' + @where_sql + N')';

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
        DROP TABLE #matched_docs;
        RAISERROR('Rule WHERE clause failed: %s', 16, 1, @val_err);
        RETURN;
    END CATCH;

    -- 4. Collect downstream steps from the DAG (recursive CTE)
    --    Start with selected steps, follow dependencies where depends_on is in the set
    CREATE TABLE #all_steps (step_id NVARCHAR(50) NOT NULL PRIMARY KEY);

    ;WITH downstream_cte AS (
        -- Seed: the directly selected steps
        SELECT step_id FROM #selected_steps
        UNION ALL
        -- Recurse: steps that depend on any step already in the set
        SELECT dep.step_id
        FROM pipeline_step_dependencies dep
        INNER JOIN downstream_cte dc ON dep.depends_on = dc.step_id
    )
    INSERT INTO #all_steps (step_id)
    SELECT DISTINCT step_id FROM downstream_cte;

    -- 5. Disable trigger
    BEGIN TRY
        DISABLE TRIGGER trg_step_state_enqueue ON document_step_state;
    END TRY
    BEGIN CATCH
        PRINT 'Warning: could not disable trigger: ' + ERROR_MESSAGE();
    END CATCH;

    BEGIN TRY

        -- 6. Reset document_step_state for matched documents x all_steps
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

        -- 7. Batch enqueue ready steps (same DAG logic as sp_sync_all_rules)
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

        -- Update queued_at on newly enqueued rows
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
        DROP TABLE #matched_docs;
        DROP TABLE #all_steps;

        -- 8. Re-enable trigger
        BEGIN TRY
            ENABLE TRIGGER trg_step_state_enqueue ON document_step_state;
        END TRY
        BEGIN CATCH
            PRINT 'Warning: could not re-enable trigger: ' + ERROR_MESSAGE();
        END CATCH;

        -- 9. Best-effort HTTP POST to bridge function
        BEGIN TRY
            DECLARE @response NVARCHAR(MAX);
            DECLARE @url NVARCHAR(MAX) = N'https://REDACTED.azurewebsites.net/api/pipeline-enqueue';
            DECLARE @payload NVARCHAR(MAX) = N'{"source":"sp_rerun_steps"}';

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
        -- Cleanup on error
        BEGIN TRY
            IF OBJECT_ID('tempdb..#selected_steps') IS NOT NULL DROP TABLE #selected_steps;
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

    PRINT 'sp_rerun_steps complete: reset_count=' + CAST(@reset_count AS NVARCHAR(20));

    -- 10. Return result set
    SELECT @reset_count AS reset_count;
END;
GO

PRINT 'Updated procedure dbo.sp_rerun_steps (full SELECT support)';
GO


-- ============================================================================
-- DONE
-- ============================================================================

PRINT '=== Migration 016 complete: Full SELECT support in where_sql ===';
GO
