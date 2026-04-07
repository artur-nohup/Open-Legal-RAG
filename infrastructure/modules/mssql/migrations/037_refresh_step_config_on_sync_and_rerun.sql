-- Migration 037: Refresh step config snapshots on sync and rerun
--
-- Fixes stale document_step_state.config / rule_id propagation for completed rows
-- and rerun paths. The current rule step definition remains the source of truth;
-- document_step_state stores the target config snapshot for the next run.

PRINT '=== Migration 037: refresh step config on sync and rerun ===';
GO


-- ============================================================================
-- PART 1: Recreate sp_sync_all_rules
-- ============================================================================

PRINT '=== PART 1: Recreate sp_sync_all_rules with config refresh ===';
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
            ON ds.row_key = dss.row_key AND ds.step_id = dss.step_id;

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

PRINT 'Recreated sp_sync_all_rules with config refresh';
GO


-- ============================================================================
-- PART 2: Recreate sp_rerun_steps
-- ============================================================================

PRINT '=== PART 2: Recreate sp_rerun_steps with desired-state refresh ===';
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

    IF NOT EXISTS (SELECT 1 FROM #matched_docs)
    BEGIN
        DROP TABLE #selected_steps;
        DROP TABLE #matched_rows;
        DROP TABLE #matched_docs;
        DROP TABLE #all_steps;
        SELECT @reset_count AS reset_count;
        RETURN;
    END;

    BEGIN TRY
        DISABLE TRIGGER trg_step_state_enqueue ON document_step_state;
    END TRY
    BEGIN CATCH
        PRINT 'Warning: could not disable trigger: ' + ERROR_MESSAGE();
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
            SELECT DISTINCT rmr.row_key
            FROM #rule_match_rows rmr
            WHERE rmr.row_key IS NOT NULL
              AND EXISTS (
                  SELECT 1
                  FROM #matched_docs md
                  WHERE md.row_key = rmr.row_key
              );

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
        INNER JOIN #all_steps ast
            ON ast.step_id = ds.step_id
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

        UPDATE dss
        SET dss.config = CASE WHEN ds.row_key IS NOT NULL THEN ds.config ELSE dss.config END,
            dss.rule_id = CASE WHEN ds.row_key IS NOT NULL THEN ds.rule_id ELSE dss.rule_id END,
            dss.should_run = CASE WHEN ds.enabled = 1 THEN 1 ELSE 0 END
        FROM document_step_state dss
        INNER JOIN #matched_docs md ON md.row_key = dss.row_key
        INNER JOIN #all_steps ast ON ast.step_id = dss.step_id
        LEFT JOIN #desired_state ds
            ON ds.row_key = dss.row_key AND ds.step_id = dss.step_id;

        UPDATE dss
        SET dss.is_done = 0,
            dss.error = NULL,
            dss.completed_at = NULL,
            dss.started_at = NULL,
            dss.queued_at = NULL,
            dss.stopped = 0,
            dss.should_run = 1,
            dss.config = ds.config,
            dss.rule_id = ds.rule_id
        FROM document_step_state dss
        INNER JOIN #desired_state ds
            ON ds.row_key = dss.row_key AND ds.step_id = dss.step_id
        INNER JOIN #all_steps ast
            ON ast.step_id = dss.step_id
        WHERE ds.enabled = 1;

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
            IF OBJECT_ID('tempdb..#selected_steps') IS NOT NULL DROP TABLE #selected_steps;
            IF OBJECT_ID('tempdb..#matched_rows') IS NOT NULL DROP TABLE #matched_rows;
            IF OBJECT_ID('tempdb..#matched_docs') IS NOT NULL DROP TABLE #matched_docs;
            IF OBJECT_ID('tempdb..#all_steps') IS NOT NULL DROP TABLE #all_steps;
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

    SELECT @reset_count AS reset_count;
END;
GO

PRINT 'Recreated sp_rerun_steps with desired-state refresh';
GO
