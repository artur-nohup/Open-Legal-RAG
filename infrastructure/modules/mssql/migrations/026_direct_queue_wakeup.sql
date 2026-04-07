-- Migration 026: SQL trigger + stored procs write directly to Storage Queue
--
-- The bridge refactor (025) replaced synchronous HTTP processing with a
-- queue-triggered wakeup signal pattern. The SQL trigger still routed through
-- an HTTP endpoint (PipelineEnqueue) on the Function App, which then dropped
-- a message into the bridge-signal Storage Queue. This HTTP hop introduced
-- cold-start latency and was unnecessary.
--
-- sp_invoke_external_rest_endpoint natively supports *.queue.core.windows.net.
-- All infrastructure (managed identity RBAC, database-scoped credential) is
-- already in place from migration 005.
--
-- This migration recreates:
--   1. trg_step_state_enqueue — trigger (@timeout 2s, direct queue write)
--   2. sp_sync_all_rules — stored proc (@timeout 30s → 2s, direct queue write)
--   3. sp_rerun_steps — stored proc (@timeout 30s → 2s, direct queue write)
--
-- Queue API: POST https://REDACTED.queue.core.windows.net/bridge-signal/messages
-- Payload: minimal XML with empty MessageText (it's just a wakeup signal)
-- Credential: database-scoped credential from migration 005
--
-- Run: sqlcmd -S REDACTED.database.windows.net -d datamanager \
--             -U REDACTED -P '...' -i 026_direct_queue_wakeup.sql

PRINT '=== Migration 026: Direct queue wakeup (bypass HTTP proxy) ===';
GO


-- ============================================================================
-- PART 1: trg_step_state_enqueue — direct queue write
-- ============================================================================

PRINT '=== PART 1: Recreate trg_step_state_enqueue ===';
GO

CREATE OR ALTER TRIGGER trg_step_state_enqueue
ON document_step_state
AFTER INSERT, UPDATE
AS
BEGIN
    SET NOCOUNT ON;
    IF TRIGGER_NESTLEVEL() > 1 RETURN;

    DECLARE @affected_keys TABLE (row_key NVARCHAR(100) NOT NULL PRIMARY KEY);
    INSERT INTO @affected_keys (row_key)
    SELECT DISTINCT row_key FROM inserted;

    DECLARE @ready TABLE (row_key NVARCHAR(100) NOT NULL, step_id NVARCHAR(50) NOT NULL, PRIMARY KEY (row_key, step_id));

    INSERT INTO @ready (row_key, step_id)
    SELECT dss.row_key, dss.step_id
    FROM document_step_state dss
    INNER JOIN @affected_keys ak ON dss.row_key = ak.row_key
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
          SELECT 1
          FROM pipeline_queue pq
          WHERE pq.row_key = dss.row_key
            AND pq.step_id = dss.step_id
            AND pq.processed_at IS NULL
      );

    -- Propagate blocked status for stopped upstream dependencies
    UPDATE dss
    SET dss.error = N'Blocked: upstream step "' + blocker.depends_on + N'" stopped'
    FROM document_step_state dss
    INNER JOIN @affected_keys ak ON dss.row_key = ak.row_key
    INNER JOIN (
        SELECT dep.step_id, dep.depends_on, dep_state.row_key
        FROM pipeline_step_dependencies dep
        INNER JOIN document_step_state dep_state
            ON dep_state.step_id = dep.depends_on
        WHERE dep_state.stopped = 1
    ) blocker ON blocker.step_id = dss.step_id AND blocker.row_key = dss.row_key
    WHERE dss.should_run = 1
      AND dss.is_done = 0
      AND dss.error IS NULL
      AND dss.stopped = 0
      AND dss.queued_at IS NULL;

    IF NOT EXISTS (SELECT 1 FROM @ready) RETURN;

    INSERT INTO pipeline_queue (row_key, step_id)
    SELECT row_key, step_id FROM @ready;

    UPDATE dss
    SET dss.queued_at = SYSDATETIMEOFFSET()
    FROM document_step_state dss
    INNER JOIN @ready r ON dss.row_key = r.row_key AND dss.step_id = r.step_id;

    -- Fire-and-forget: write directly to bridge-signal Storage Queue.
    -- No HTTP proxy, no Function App cold start.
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
        DECLARE @err_msg NVARCHAR(4000) = ERROR_MESSAGE();
    END CATCH;
END;
GO

PRINT 'Recreated trigger trg_step_state_enqueue (direct queue write)';
GO


-- ============================================================================
-- PART 2: sp_sync_all_rules — direct queue write, timeout 30s → 2s
-- ============================================================================

PRINT '=== PART 2: Recreate sp_sync_all_rules ===';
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

        -- 11. Best-effort: write directly to bridge-signal Storage Queue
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

PRINT 'Recreated sp_sync_all_rules (direct queue write, timeout 2s)';
GO


-- ============================================================================
-- PART 3: sp_rerun_steps — direct queue write, timeout 30s → 2s
-- ============================================================================

PRINT '=== PART 3: Recreate sp_rerun_steps ===';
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

        -- 9. Best-effort: write directly to bridge-signal Storage Queue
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

PRINT 'Recreated sp_rerun_steps (direct queue write, timeout 2s)';
GO


-- ============================================================================
-- DONE
-- ============================================================================

PRINT '=== Migration 026 complete ===';
PRINT '';
PRINT 'All 3 SQL objects now write directly to Storage Queue:';
PRINT '  URL: https://REDACTED.queue.core.windows.net/bridge-signal/messages';
PRINT '  Credential: database-scoped (managed identity)';
PRINT '  Timeout: 2s (was 30s for stored procs)';
PRINT '';
PRINT 'The PipelineEnqueue HTTP endpoint on the Function App is no longer needed.';
GO
