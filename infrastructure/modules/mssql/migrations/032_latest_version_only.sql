-- Migration 032: Reintroduce latest_version_only for SQL rules
--
-- Adds a foundational latest-version flag back to the rule system so WHERE
-- rules do not need to embed per-rule ROW_NUMBER() or MAX-subquery patterns.
--
-- Changes:
--   1. Add pipeline_rules.latest_version_only (default 0)
--   2. Add pipeline_rule_versions.latest_version_only (default 0)
--   3. Update sp_validate_where_sql to accept @latest_version_only
--   4. Update sp_sync_all_rules to apply latest-version filtering centrally
--   5. Update sp_rerun_steps to respect the stored rule flag
--
-- Scope:
--   - Supported for normal WHERE-clause rules only
--   - Explicitly rejected for full SELECT rules that already control row
--     selection themselves
--
-- Run: sqlcmd -S REDACTED.database.windows.net -d datamanager \
--             -U REDACTED -P '...' -i 032_latest_version_only.sql

PRINT '=== Migration 032: latest_version_only ===';
GO


-- ============================================================================
-- PART 1: Add latest_version_only columns
-- ============================================================================

PRINT '=== PART 1: Add latest_version_only columns ===';
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('pipeline_rules') AND name = 'latest_version_only'
)
BEGIN
    ALTER TABLE pipeline_rules
    ADD latest_version_only BIT NOT NULL
        CONSTRAINT DF_pipeline_rules_latest_version_only DEFAULT 0 WITH VALUES;
    PRINT 'Added pipeline_rules.latest_version_only';
END
ELSE
    PRINT 'pipeline_rules.latest_version_only already exists';
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('pipeline_rule_versions') AND name = 'latest_version_only'
)
BEGIN
    ALTER TABLE pipeline_rule_versions
    ADD latest_version_only BIT NOT NULL
        CONSTRAINT DF_pipeline_rule_versions_latest_version_only DEFAULT 0 WITH VALUES;
    PRINT 'Added pipeline_rule_versions.latest_version_only';
END
ELSE
    PRINT 'pipeline_rule_versions.latest_version_only already exists';
GO


-- ============================================================================
-- PART 2: sp_validate_where_sql
-- ============================================================================

PRINT '=== PART 2: Recreate sp_validate_where_sql ===';
GO

CREATE OR ALTER PROCEDURE dbo.sp_validate_where_sql
    @where_sql NVARCHAR(MAX),
    @latest_version_only BIT = 0
AS
BEGIN
    SET NOCOUNT ON;

    DECLARE @valid BIT = 0;
    DECLARE @error NVARCHAR(MAX) = NULL;
    DECLARE @matched_count INT = 0;
    DECLARE @sql NVARCHAR(MAX);
    DECLARE @is_full_select BIT = 0;
    DECLARE @latest_filter NVARCHAR(MAX) = N'';

    IF UPPER(LTRIM(@where_sql)) LIKE 'SELECT%'
        SET @is_full_select = 1;

    IF @latest_version_only = 1
    BEGIN
        IF @is_full_select = 1
        BEGIN
            SELECT CAST(0 AS BIT) AS valid,
                   N'latest_version_only is only supported for WHERE-clause rules, not full SELECT rules' AS error,
                   0 AS matched_count;
            RETURN;
        END;

        SET @latest_filter = N' AND (
            dm.[doc_version] IS NULL
            OR NOT EXISTS (
                SELECT 1
                FROM document_metadata d2
                WHERE d2.[doc_base_key] = dm.[doc_base_key]
                  AND d2.[doc_version_num] > dm.[doc_version_num]
            )
        )';
    END;

    BEGIN TRY
        EXECUTE AS USER = 'rule_validator';

        IF @is_full_select = 1
            SET @sql = N'SET PARSEONLY ON; ' + @where_sql + N'; SET PARSEONLY OFF;';
        ELSE
            SET @sql =
                N'SET PARSEONLY ON; ' +
                N'SELECT dm.row_key ' +
                N'FROM document_metadata dm ' +
                N'LEFT JOIN document_system_state sys ON sys.row_key = dm.row_key ' +
                N'LEFT JOIN extraction_outputs eo ON eo.row_key = dm.row_key ' +
                N'LEFT JOIN field_extraction_outputs feo ON feo.row_key = dm.row_key ' +
                N'LEFT JOIN chunking_runs cr ON cr.row_key = dm.row_key ' +
                N'LEFT JOIN embedding_runs er ON er.row_key = dm.row_key ' +
                N'LEFT JOIN anonymisation_runs ar ON ar.row_key = dm.row_key ' +
                N'LEFT JOIN indexing_outputs io ON io.row_key = dm.row_key ' +
                N'WHERE (' + @where_sql + N')' + @latest_filter +
                N'; SET PARSEONLY OFF;';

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
                IF @is_full_select = 1
                    SET @sql = N'SELECT @cnt = COUNT(*) FROM (' + @where_sql + N') AS _q';
                ELSE
                    SET @sql =
                        N'SELECT @cnt = COUNT(*) ' +
                        N'FROM document_metadata dm ' +
                        N'LEFT JOIN document_system_state sys ON sys.row_key = dm.row_key ' +
                        N'LEFT JOIN extraction_outputs eo ON eo.row_key = dm.row_key ' +
                        N'LEFT JOIN field_extraction_outputs feo ON feo.row_key = dm.row_key ' +
                        N'LEFT JOIN chunking_runs cr ON cr.row_key = dm.row_key ' +
                        N'LEFT JOIN embedding_runs er ON er.row_key = dm.row_key ' +
                        N'LEFT JOIN anonymisation_runs ar ON ar.row_key = dm.row_key ' +
                        N'LEFT JOIN indexing_outputs io ON io.row_key = dm.row_key ' +
                        N'WHERE (' + @where_sql + N')' + @latest_filter;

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

PRINT 'Recreated sp_validate_where_sql (latest_version_only support)';
GO


-- ============================================================================
-- PART 3: sp_sync_all_rules
-- ============================================================================

PRINT '=== PART 3: Recreate sp_sync_all_rules ===';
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
        DECLARE @cur_where_sql NVARCHAR(MAX);
        DECLARE @cur_latest_version_only BIT;
        DECLARE @cur_priority INT;

        DECLARE rule_cursor CURSOR LOCAL FAST_FORWARD FOR
            SELECT rule_id, where_sql, latest_version_only, priority
            FROM pipeline_rules
            WHERE is_active = 1
            ORDER BY priority ASC;

        OPEN rule_cursor;
        FETCH NEXT FROM rule_cursor INTO @cur_rule_id, @cur_where_sql, @cur_latest_version_only, @cur_priority;

        WHILE @@FETCH_STATUS = 0
        BEGIN
            CREATE TABLE #rule_matches (row_key NVARCHAR(100) NOT NULL PRIMARY KEY);

            BEGIN TRY
                EXECUTE AS USER = 'rule_validator';

                DECLARE @match_sql NVARCHAR(MAX);
                DECLARE @latest_filter NVARCHAR(MAX) = N'';

                IF @cur_latest_version_only = 1
                BEGIN
                    IF UPPER(LTRIM(@cur_where_sql)) LIKE 'SELECT%'
                        RAISERROR('latest_version_only is only supported for WHERE-clause rules, not full SELECT rules', 16, 1);

                    SET @latest_filter = N' AND (
                        dm.[doc_version] IS NULL
                        OR NOT EXISTS (
                            SELECT 1
                            FROM document_metadata d2
                            WHERE d2.[doc_base_key] = dm.[doc_base_key]
                              AND d2.[doc_version_num] > dm.[doc_version_num]
                        )
                    )';
                END;

                IF UPPER(LTRIM(@cur_where_sql)) LIKE 'SELECT%'
                    SET @match_sql = N'INSERT INTO #rule_matches (row_key) ' + @cur_where_sql;
                ELSE
                    SET @match_sql =
                        N'INSERT INTO #rule_matches (row_key) ' +
                        N'SELECT dm.row_key ' +
                        N'FROM document_metadata dm ' +
                        N'LEFT JOIN document_system_state sys ON sys.row_key = dm.row_key ' +
                        N'LEFT JOIN extraction_outputs eo ON eo.row_key = dm.row_key ' +
                        N'LEFT JOIN field_extraction_outputs feo ON feo.row_key = dm.row_key ' +
                        N'LEFT JOIN chunking_runs cr ON cr.row_key = dm.row_key ' +
                        N'LEFT JOIN embedding_runs er ON er.row_key = dm.row_key ' +
                        N'LEFT JOIN anonymisation_runs ar ON ar.row_key = dm.row_key ' +
                        N'LEFT JOIN indexing_outputs io ON io.row_key = dm.row_key ' +
                        N'WHERE (' + @cur_where_sql + N')' + @latest_filter;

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
                FETCH NEXT FROM rule_cursor INTO @cur_rule_id, @cur_where_sql, @cur_latest_version_only, @cur_priority;
                CONTINUE;
            END CATCH;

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

            FETCH NEXT FROM rule_cursor INTO @cur_rule_id, @cur_where_sql, @cur_latest_version_only, @cur_priority;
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

        DECLARE @total_inserted INT = @@ROWCOUNT;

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

    SELECT @new_queued AS new_queued, @already_done AS already_done, @cancelled AS cancelled;
END;
GO

PRINT 'Recreated sp_sync_all_rules (latest_version_only support)';
GO


-- ============================================================================
-- PART 4: sp_rerun_steps
-- ============================================================================

PRINT '=== PART 4: Recreate sp_rerun_steps ===';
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

    DECLARE @where_sql NVARCHAR(MAX);
    DECLARE @latest_version_only BIT;
    SELECT
        @where_sql = where_sql,
        @latest_version_only = latest_version_only
    FROM pipeline_rules
    WHERE rule_id = @rule_id;

    IF @where_sql IS NULL
    BEGIN
        DROP TABLE #selected_steps;
        DECLARE @rule_id_str NVARCHAR(36) = CAST(@rule_id AS NVARCHAR(36));
        RAISERROR('Rule not found: %s', 16, 1, @rule_id_str);
        RETURN;
    END;

    CREATE TABLE #matched_docs (row_key NVARCHAR(100) NOT NULL PRIMARY KEY);

    BEGIN TRY
        EXECUTE AS USER = 'rule_validator';

        DECLARE @match_sql NVARCHAR(MAX);
        DECLARE @latest_filter NVARCHAR(MAX) = N'';

        IF @latest_version_only = 1
        BEGIN
            IF UPPER(LTRIM(@where_sql)) LIKE 'SELECT%'
                RAISERROR('latest_version_only is only supported for WHERE-clause rules, not full SELECT rules', 16, 1);

            SET @latest_filter = N' AND (
                dm.[doc_version] IS NULL
                OR NOT EXISTS (
                    SELECT 1
                    FROM document_metadata d2
                    WHERE d2.[doc_base_key] = dm.[doc_base_key]
                      AND d2.[doc_version_num] > dm.[doc_version_num]
                )
            )';
        END;

        IF UPPER(LTRIM(@where_sql)) LIKE 'SELECT%'
            SET @match_sql = N'INSERT INTO #matched_docs (row_key) ' + @where_sql;
        ELSE
            SET @match_sql =
                N'INSERT INTO #matched_docs (row_key) ' +
                N'SELECT dm.row_key ' +
                N'FROM document_metadata dm ' +
                N'LEFT JOIN document_system_state sys ON sys.row_key = dm.row_key ' +
                N'LEFT JOIN extraction_outputs eo ON eo.row_key = dm.row_key ' +
                N'LEFT JOIN field_extraction_outputs feo ON feo.row_key = dm.row_key ' +
                N'LEFT JOIN chunking_runs cr ON cr.row_key = dm.row_key ' +
                N'LEFT JOIN embedding_runs er ON er.row_key = dm.row_key ' +
                N'LEFT JOIN anonymisation_runs ar ON ar.row_key = dm.row_key ' +
                N'LEFT JOIN indexing_outputs io ON io.row_key = dm.row_key ' +
                N'WHERE (' + @where_sql + N')' + @latest_filter;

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

        UPDATE dss
        SET dss.queued_at = SYSDATETIMEOFFSET()
        FROM document_step_state dss
        INNER JOIN pipeline_queue pq
            ON pq.row_key = dss.row_key
           AND pq.step_id = dss.step_id
        WHERE dss.queued_at IS NULL
          AND pq.processed_at IS NULL;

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

    DROP TABLE #matched_docs;
    DROP TABLE #all_steps;
    DROP TABLE #selected_steps;

    PRINT 'sp_rerun_steps complete: reset_count=' + CAST(@reset_count AS NVARCHAR(20));
    SELECT @reset_count AS reset_count;
END;
GO

PRINT 'Recreated sp_rerun_steps (latest_version_only support)';
GO
