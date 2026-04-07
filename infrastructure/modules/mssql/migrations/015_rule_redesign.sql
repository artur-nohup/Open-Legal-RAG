-- Migration 015: Rule system redesign
--
-- Replaces the JSON DSL condition system (conditions_json, group_logic, etc.)
-- with raw SQL WHERE clauses executed under a restricted user for safety.
-- Adds priority-based sync, immutable versioning, and incremental sync.
--
-- Key changes:
--   1. Clear existing rule data (clean slate for redesign)
--   2. Drop old columns from pipeline_rules (conditions_json, group_logic, etc.)
--   3. Add where_sql column to pipeline_rules
--   4. Add enabled column to pipeline_rule_steps
--   5. Create pipeline_rule_versions table (immutable audit trail)
--   6. Drop old sp_apply_rule + fn_build_condition_sql
--   7. Create restricted rule_validator user (SELECT-only on document_metadata)
--   8. Create sp_validate_where_sql (safe validation of user-provided SQL)
--   9. Create sp_sync_all_rules (priority-based incremental sync)
--  10. Create sp_rerun_steps (reset + re-enqueue selected steps + downstream)
--  11. Update FK constraint on document_step_state.rule_id to ON DELETE SET NULL
--  12. Recreate trg_step_state_enqueue trigger
--
-- Run: sqlcmd -S REDACTED.database.windows.net -d datamanager \
--             -U REDACTED -P '...' -i 010_rule_redesign.sql


-- ============================================================================
-- PART 1a: Clean slate + schema changes
-- ============================================================================

PRINT '=== PART 1a: Clean slate + schema changes ===';

-- Clear existing data (fresh start)
DELETE FROM document_step_state;
DELETE FROM pipeline_rule_steps;
DELETE FROM pipeline_rules;
PRINT 'Cleared existing rule data (document_step_state, pipeline_rule_steps, pipeline_rules)';
GO

-- Drop default constraints on columns we are about to remove.
-- Must drop these before the columns themselves.
DECLARE @drop_defaults NVARCHAR(MAX) = N'';

SELECT @drop_defaults = @drop_defaults +
    N'ALTER TABLE pipeline_rules DROP CONSTRAINT ' + QUOTENAME(dc.name) + N'; '
FROM sys.default_constraints dc
JOIN sys.columns c ON dc.parent_object_id = c.object_id AND dc.parent_column_id = c.column_id
WHERE c.object_id = OBJECT_ID('pipeline_rules')
  AND c.name IN (
      'conditions_json', 'group_logic', 'latest_only',
      'max_matches', 'last_applied_at', 'last_applied_count'
  );

IF LEN(@drop_defaults) > 0
BEGIN
    EXEC sp_executesql @drop_defaults;
    PRINT 'Dropped default constraints on old pipeline_rules columns';
END
ELSE
    PRINT 'No default constraints to drop on old pipeline_rules columns';
GO

-- Drop old columns from pipeline_rules
IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('pipeline_rules') AND name = 'conditions_json'
)
BEGIN
    ALTER TABLE pipeline_rules DROP COLUMN conditions_json;
    PRINT 'Dropped column conditions_json';
END
GO

IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('pipeline_rules') AND name = 'group_logic'
)
BEGIN
    ALTER TABLE pipeline_rules DROP COLUMN group_logic;
    PRINT 'Dropped column group_logic';
END
GO

IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('pipeline_rules') AND name = 'latest_only'
)
BEGIN
    ALTER TABLE pipeline_rules DROP COLUMN latest_only;
    PRINT 'Dropped column latest_only';
END
GO

IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('pipeline_rules') AND name = 'max_matches'
)
BEGIN
    ALTER TABLE pipeline_rules DROP COLUMN max_matches;
    PRINT 'Dropped column max_matches';
END
GO

IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('pipeline_rules') AND name = 'last_applied_at'
)
BEGIN
    ALTER TABLE pipeline_rules DROP COLUMN last_applied_at;
    PRINT 'Dropped column last_applied_at';
END
GO

IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('pipeline_rules') AND name = 'last_applied_count'
)
BEGIN
    ALTER TABLE pipeline_rules DROP COLUMN last_applied_count;
    PRINT 'Dropped column last_applied_count';
END
GO

-- Add new where_sql column
IF NOT EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('pipeline_rules') AND name = 'where_sql'
)
BEGIN
    ALTER TABLE pipeline_rules ADD where_sql NVARCHAR(MAX) NOT NULL DEFAULT '1=0';
    PRINT 'Added column where_sql to pipeline_rules';
END
ELSE
    PRINT 'Column where_sql already exists on pipeline_rules';
GO

-- Add enabled column to pipeline_rule_steps
IF NOT EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('pipeline_rule_steps') AND name = 'enabled'
)
BEGIN
    ALTER TABLE pipeline_rule_steps ADD enabled BIT NOT NULL DEFAULT 1;
    PRINT 'Added column enabled to pipeline_rule_steps';
END
ELSE
    PRINT 'Column enabled already exists on pipeline_rule_steps';
GO


-- ============================================================================
-- PART 1a-2: Create pipeline_rule_versions table
-- ============================================================================

PRINT '=== PART 1a-2: Create pipeline_rule_versions table ===';

IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = 'pipeline_rule_versions')
BEGIN
    CREATE TABLE pipeline_rule_versions (
        version_id     BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        rule_id        UNIQUEIDENTIFIER NOT NULL,
        version_num    INT              NOT NULL,
        name           NVARCHAR(200)    NOT NULL,
        description    NVARCHAR(MAX)    NULL,
        where_sql      NVARCHAR(MAX)    NOT NULL,
        priority       INT              NOT NULL,
        is_active      BIT              NOT NULL,
        steps_json     NVARCHAR(MAX)    NOT NULL,
        created_at     DATETIMEOFFSET   NOT NULL DEFAULT SYSDATETIMEOFFSET(),
        CONSTRAINT fk_prv_rule FOREIGN KEY (rule_id)
            REFERENCES pipeline_rules(rule_id) ON DELETE CASCADE,
        CONSTRAINT uq_prv_rule_version UNIQUE (rule_id, version_num)
    );
    PRINT 'Created table pipeline_rule_versions';
END
ELSE
    PRINT 'Table pipeline_rule_versions already exists';
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('pipeline_rule_versions') AND name = 'idx_prv_rule'
)
BEGIN
    CREATE INDEX idx_prv_rule ON pipeline_rule_versions (rule_id, version_num DESC);
    PRINT 'Created index idx_prv_rule';
END
GO


-- ============================================================================
-- PART 1b: Drop old objects
-- ============================================================================

PRINT '=== PART 1b: Drop old objects ===';

DROP PROCEDURE IF EXISTS dbo.sp_apply_rule;
PRINT 'Dropped procedure sp_apply_rule (if existed)';
GO

DROP FUNCTION IF EXISTS dbo.fn_build_condition_sql;
PRINT 'Dropped function fn_build_condition_sql (if existed)';
GO


-- ============================================================================
-- PART 1c: Create restricted user + validation SP
-- ============================================================================

PRINT '=== PART 1c: Create restricted user + validation SP ===';

-- Create user without login (contained database user)
IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = 'rule_validator')
BEGIN
    CREATE USER rule_validator WITHOUT LOGIN;
    PRINT 'Created user rule_validator';
END
ELSE
    PRINT 'User rule_validator already exists';
GO

-- Grant SELECT on document_metadata only
GRANT SELECT ON document_metadata TO rule_validator;
PRINT 'Granted SELECT on document_metadata to rule_validator';
GO

-- sp_validate_where_sql: validates user-provided WHERE clauses safely
CREATE OR ALTER PROCEDURE dbo.sp_validate_where_sql
    @where_sql NVARCHAR(MAX)
AS
BEGIN
    SET NOCOUNT ON;

    DECLARE @valid BIT = 0;
    DECLARE @error NVARCHAR(MAX) = NULL;
    DECLARE @matched_count INT = 0;
    DECLARE @sql NVARCHAR(MAX);

    -- Phase 1: syntax validation using PARSEONLY under restricted user
    BEGIN TRY
        EXECUTE AS USER = 'rule_validator';

        SET @sql = N'SET PARSEONLY ON; SELECT dm.row_key FROM document_metadata dm WHERE (' + @where_sql + N'); SET PARSEONLY OFF;';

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
                SET @sql = N'SELECT @cnt = COUNT(*) FROM document_metadata dm WHERE (' + @where_sql + N')';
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

PRINT 'Created procedure dbo.sp_validate_where_sql';
GO


-- ============================================================================
-- PART 1d: Create sp_sync_all_rules
-- ============================================================================

PRINT '=== PART 1d: Create sp_sync_all_rules ===';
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

                DECLARE @match_sql NVARCHAR(MAX) = N'INSERT INTO #rule_matches (row_key) SELECT dm.row_key FROM document_metadata dm WHERE (' + @cur_where_sql + N')';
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

PRINT 'Created procedure dbo.sp_sync_all_rules';
GO


-- ============================================================================
-- PART 1e: Create sp_rerun_steps
-- ============================================================================

PRINT '=== PART 1e: Create sp_rerun_steps ===';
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

        DECLARE @match_sql NVARCHAR(MAX) = N'INSERT INTO #matched_docs (row_key) SELECT dm.row_key FROM document_metadata dm WHERE (' + @where_sql + N')';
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

PRINT 'Created procedure dbo.sp_rerun_steps';
GO


-- ============================================================================
-- PART 1f: Update FK constraint on document_step_state.rule_id
-- ============================================================================

PRINT '=== PART 1f: Update FK constraint ===';

IF EXISTS (
    SELECT 1 FROM sys.foreign_keys WHERE name = 'fk_dss_rule'
)
BEGIN
    ALTER TABLE document_step_state DROP CONSTRAINT fk_dss_rule;
    PRINT 'Dropped old FK constraint fk_dss_rule';
END
GO

ALTER TABLE document_step_state ADD CONSTRAINT fk_dss_rule
    FOREIGN KEY (rule_id) REFERENCES pipeline_rules(rule_id) ON DELETE SET NULL;
PRINT 'Created FK constraint fk_dss_rule with ON DELETE SET NULL';
GO


-- ============================================================================
-- PART 1g: Recreate the trigger
-- ============================================================================

PRINT '=== PART 1g: Recreate trigger trg_step_state_enqueue ===';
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
        DECLARE @err_msg NVARCHAR(4000) = ERROR_MESSAGE();
    END CATCH;
END;
GO

PRINT 'Created trigger trg_step_state_enqueue on document_step_state';
GO


-- ============================================================================
-- DONE
-- ============================================================================

PRINT '=== Migration 010 complete: Rule system redesign ===';
GO
