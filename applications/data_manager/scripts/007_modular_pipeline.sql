-- Migration 007: Modular pipeline schema
--
-- Replaces the per-step columns on document_metadata ({step}_should, {step}_done,
-- {step}_error, etc.) and the per-step staging/output tables with a fully generic,
-- DAG-driven pipeline system.
--
-- New tables:
--   pipeline_steps              -- step registry (extraction, chunking, etc.)
--   pipeline_step_dependencies  -- DAG edges between steps
--   pipeline_rules              -- rule definitions (replaces JSON on file share)
--   pipeline_rule_steps         -- which steps a rule enables + per-step config
--   document_step_state         -- per-document, per-step state machine
--   pipeline_queue              -- unified staging table for bridge function
--   document_step_outputs       -- unified output table
--
-- After creating new tables, seeds step data, creates the helper function
-- fn_build_condition_sql, the stored procedure sp_apply_rule, and the new
-- trigger trg_step_state_enqueue on document_step_state.
--
-- Finally drops old per-step objects (trigger, indexes, staging tables, output
-- tables, columns).
--
-- NOTE: pipeline_queue entries that the bridge function skips (e.g. step has
-- no registered queue handler) are never marked processed_at.  The bridge
-- function should mark unhandled rows as processed to prevent infinite retries.
-- (Issue 2.4 — requires bridge function fix, not SQL-only.)
--
-- Run: sqlcmd -S REDACTED.database.windows.net -d datamanager \
--             -U REDACTED -P '...' -i 007_modular_pipeline.sql

-- ============================================================================
-- PART 1: Create new tables
-- ============================================================================

-- ── 1a. pipeline_steps ──

IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = 'pipeline_steps')
BEGIN
    CREATE TABLE pipeline_steps (
        step_id       NVARCHAR(50)  NOT NULL PRIMARY KEY,
        queue_name    NVARCHAR(100) NOT NULL,
        display_name  NVARCHAR(200) NULL,
        display_order INT           NOT NULL DEFAULT 0,
        is_active     BIT           NOT NULL DEFAULT 1
    );
    PRINT 'Created table pipeline_steps';
END
ELSE
    PRINT 'Table pipeline_steps already exists';
GO

-- ── 1b. pipeline_step_dependencies ──

IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = 'pipeline_step_dependencies')
BEGIN
    CREATE TABLE pipeline_step_dependencies (
        step_id    NVARCHAR(50) NOT NULL,
        depends_on NVARCHAR(50) NOT NULL,
        is_hard    BIT          NOT NULL DEFAULT 1,
        CONSTRAINT pk_psd PRIMARY KEY (step_id, depends_on),
        CONSTRAINT fk_psd_step FOREIGN KEY (step_id)
            REFERENCES pipeline_steps(step_id),
        CONSTRAINT fk_psd_dep FOREIGN KEY (depends_on)
            REFERENCES pipeline_steps(step_id),
        CONSTRAINT chk_psd_no_self CHECK (step_id <> depends_on)
    );
    PRINT 'Created table pipeline_step_dependencies';
END
ELSE
    PRINT 'Table pipeline_step_dependencies already exists';
GO

-- ── 1c. pipeline_rules ──

IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = 'pipeline_rules')
BEGIN
    CREATE TABLE pipeline_rules (
        rule_id            UNIQUEIDENTIFIER NOT NULL DEFAULT NEWID() PRIMARY KEY,
        name               NVARCHAR(200)    NOT NULL,
        description        NVARCHAR(MAX)    NULL,
        conditions_json    NVARCHAR(MAX)    NOT NULL,
        group_logic        NVARCHAR(3)      NOT NULL DEFAULT 'AND',
        latest_only        BIT              NOT NULL DEFAULT 1,
        max_matches        INT              NULL,
        priority           INT              NOT NULL DEFAULT 0,
        is_active          BIT              NOT NULL DEFAULT 1,
        created_at         DATETIMEOFFSET   NOT NULL DEFAULT SYSDATETIMEOFFSET(),
        updated_at         DATETIMEOFFSET   NOT NULL DEFAULT SYSDATETIMEOFFSET(),
        last_applied_at    DATETIMEOFFSET   NULL,
        last_applied_count INT              NULL
    );
    PRINT 'Created table pipeline_rules';
END
ELSE
    PRINT 'Table pipeline_rules already exists';
GO

-- ── 1d. pipeline_rule_steps ──

IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = 'pipeline_rule_steps')
BEGIN
    CREATE TABLE pipeline_rule_steps (
        rule_id     UNIQUEIDENTIFIER NOT NULL,
        step_id     NVARCHAR(50)     NOT NULL,
        step_config NVARCHAR(MAX)    NULL,
        CONSTRAINT pk_prs PRIMARY KEY (rule_id, step_id),
        CONSTRAINT fk_prs_rule FOREIGN KEY (rule_id)
            REFERENCES pipeline_rules(rule_id) ON DELETE CASCADE,
        CONSTRAINT fk_prs_step FOREIGN KEY (step_id)
            REFERENCES pipeline_steps(step_id)
    );
    PRINT 'Created table pipeline_rule_steps';
END
ELSE
    PRINT 'Table pipeline_rule_steps already exists';
GO

-- ── 1e. document_step_state ──

IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = 'document_step_state')
BEGIN
    CREATE TABLE document_step_state (
        row_key      NVARCHAR(100)    NOT NULL,
        step_id      NVARCHAR(50)     NOT NULL,
        should_run   BIT              NOT NULL DEFAULT 0,
        is_done      BIT              NOT NULL DEFAULT 0,
        error        NVARCHAR(MAX)    NULL,
        config       NVARCHAR(MAX)    NULL,
        stopped      BIT              NOT NULL DEFAULT 0,
        rule_id      UNIQUEIDENTIFIER NULL,
        queued_at    DATETIMEOFFSET   NULL,
        completed_at DATETIMEOFFSET   NULL,
        CONSTRAINT pk_dss PRIMARY KEY (row_key, step_id),
        CONSTRAINT fk_dss_doc FOREIGN KEY (row_key)
            REFERENCES document_metadata(row_key) ON DELETE CASCADE,
        CONSTRAINT fk_dss_step FOREIGN KEY (step_id)
            REFERENCES pipeline_steps(step_id),
        CONSTRAINT fk_dss_rule FOREIGN KEY (rule_id)
            REFERENCES pipeline_rules(rule_id)
    );
    PRINT 'Created table document_step_state';
END
ELSE
    PRINT 'Table document_step_state already exists';
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('document_step_state') AND name = 'idx_dss_ready'
)
BEGIN
    CREATE INDEX idx_dss_ready
    ON document_step_state (step_id, should_run, is_done)
    WHERE should_run = 1 AND is_done = 0 AND error IS NULL;
    PRINT 'Created index idx_dss_ready';
END
GO

-- ── 1f. pipeline_queue ──

IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = 'pipeline_queue')
BEGIN
    CREATE TABLE pipeline_queue (
        id          BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        row_key     NVARCHAR(100)  NOT NULL,
        step_id     NVARCHAR(50)   NOT NULL,
        queued_at   DATETIMEOFFSET NOT NULL DEFAULT SYSDATETIMEOFFSET(),
        processed_at DATETIMEOFFSET NULL
    );
    PRINT 'Created table pipeline_queue';
END
ELSE
    PRINT 'Table pipeline_queue already exists';
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('pipeline_queue') AND name = 'idx_pq_unprocessed'
)
BEGIN
    CREATE INDEX idx_pq_unprocessed
    ON pipeline_queue (processed_at)
    WHERE processed_at IS NULL;
    PRINT 'Created index idx_pq_unprocessed';
END
GO

-- ── 1g. document_step_outputs ──

IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = 'document_step_outputs')
BEGIN
    CREATE TABLE document_step_outputs (
        row_key      NVARCHAR(100)  NOT NULL,
        step_id      NVARCHAR(50)   NOT NULL,
        output_json  NVARCHAR(MAX)  NOT NULL,
        completed_at DATETIMEOFFSET NOT NULL DEFAULT SYSDATETIMEOFFSET(),
        CONSTRAINT pk_dso PRIMARY KEY (row_key, step_id),
        CONSTRAINT fk_dso_doc FOREIGN KEY (row_key)
            REFERENCES document_metadata(row_key) ON DELETE CASCADE,
        CONSTRAINT fk_dso_step FOREIGN KEY (step_id)
            REFERENCES pipeline_steps(step_id)
    );
    PRINT 'Created table document_step_outputs';
END
ELSE
    PRINT 'Table document_step_outputs already exists';
GO


-- ============================================================================
-- PART 2: Seed data
-- ============================================================================

-- ── pipeline_steps ──

IF NOT EXISTS (SELECT 1 FROM pipeline_steps WHERE step_id = 'extraction')
    INSERT INTO pipeline_steps (step_id, queue_name, display_name, display_order)
    VALUES ('extraction', 'extraction-tasks', 'Extraction', 10);

IF NOT EXISTS (SELECT 1 FROM pipeline_steps WHERE step_id = 'field_extraction')
    INSERT INTO pipeline_steps (step_id, queue_name, display_name, display_order)
    VALUES ('field_extraction', 'field-extraction-tasks', 'Field Extraction', 20);

IF NOT EXISTS (SELECT 1 FROM pipeline_steps WHERE step_id = 'chunking')
    INSERT INTO pipeline_steps (step_id, queue_name, display_name, display_order)
    VALUES ('chunking', 'chunking-tasks', 'Chunking', 30);

IF NOT EXISTS (SELECT 1 FROM pipeline_steps WHERE step_id = 'embedding')
    INSERT INTO pipeline_steps (step_id, queue_name, display_name, display_order)
    VALUES ('embedding', 'embedding-tasks', 'Embedding', 40);

PRINT 'Seeded pipeline_steps';
GO

-- ── pipeline_step_dependencies ──

IF NOT EXISTS (SELECT 1 FROM pipeline_step_dependencies WHERE step_id = 'field_extraction' AND depends_on = 'extraction')
    INSERT INTO pipeline_step_dependencies (step_id, depends_on, is_hard) VALUES ('field_extraction', 'extraction', 1);

IF NOT EXISTS (SELECT 1 FROM pipeline_step_dependencies WHERE step_id = 'chunking' AND depends_on = 'extraction')
    INSERT INTO pipeline_step_dependencies (step_id, depends_on, is_hard) VALUES ('chunking', 'extraction', 1);

IF NOT EXISTS (SELECT 1 FROM pipeline_step_dependencies WHERE step_id = 'chunking' AND depends_on = 'field_extraction')
    INSERT INTO pipeline_step_dependencies (step_id, depends_on, is_hard) VALUES ('chunking', 'field_extraction', 0);

IF NOT EXISTS (SELECT 1 FROM pipeline_step_dependencies WHERE step_id = 'embedding' AND depends_on = 'chunking')
    INSERT INTO pipeline_step_dependencies (step_id, depends_on, is_hard) VALUES ('embedding', 'chunking', 1);

PRINT 'Seeded pipeline_step_dependencies';
GO


-- ============================================================================
-- PART 3: Helper function — fn_build_condition_sql
-- ============================================================================
-- Returns a T-SQL WHERE fragment for a single condition (field, operator, value).
-- Mirrors the TypeScript buildFlatConditionsWhere logic in queries.ts.
-- Values are escaped via REPLACE(@value, '''', '''''') and wrapped in N'...'
-- to prevent SQL injection.  Field names are wrapped in square brackets.
-- LIKE metacharacters (%, _, [) are escaped for starts_with / ends_with /
-- contains / not_contains so user values such as "100%" match literally.
-- ============================================================================

CREATE OR ALTER FUNCTION dbo.fn_build_condition_sql(
    @field    NVARCHAR(200),
    @operator NVARCHAR(50),
    @value    NVARCHAR(MAX)
)
RETURNS NVARCHAR(MAX)
AS
BEGIN
    DECLARE @col NVARCHAR(210) = QUOTENAME(@field);
    DECLARE @escaped NVARCHAR(MAX) = REPLACE(@value, '''', '''''');
    -- Escape LIKE metacharacters for operators that auto-wrap with %
    DECLARE @like_escaped NVARCHAR(MAX) = REPLACE(REPLACE(REPLACE(@escaped, N'[', N'[[]'), N'%', N'[%]'), N'_', N'[_]');
    DECLARE @result NVARCHAR(MAX);
    DECLARE @cs NVARCHAR(50) = N'COLLATE Latin1_General_BIN';

    SET @result = CASE @operator
        -- Equality (case-insensitive, default collation)
        WHEN 'eq'       THEN @col + N' = N''' + @escaped + N''''
        WHEN 'neq'      THEN @col + N' != N''' + @escaped + N''''

        -- Case-sensitive equality
        WHEN 'eq_cs'    THEN @col + N' ' + @cs + N' = N''' + @escaped + N''''
        WHEN 'neq_cs'   THEN @col + N' ' + @cs + N' != N''' + @escaped + N''''

        -- LIKE pattern (caller provides wildcards)
        WHEN 'like'     THEN @col + N' LIKE N''' + @escaped + N''''
        WHEN 'not_like' THEN @col + N' NOT LIKE N''' + @escaped + N''''

        -- Case-sensitive LIKE
        WHEN 'like_cs'     THEN @col + N' ' + @cs + N' LIKE N''' + @escaped + N''''
        WHEN 'not_like_cs' THEN @col + N' ' + @cs + N' NOT LIKE N''' + @escaped + N''''

        -- String operations (auto-wrap with %, metacharacters escaped)
        WHEN 'starts_with'  THEN @col + N' LIKE N''' + @like_escaped + N'%'''
        WHEN 'ends_with'    THEN @col + N' LIKE N''%' + @like_escaped + N''''
        WHEN 'contains'     THEN @col + N' LIKE N''%' + @like_escaped + N'%'''
        WHEN 'not_contains' THEN @col + N' NOT LIKE N''%' + @like_escaped + N'%'''

        -- Null checks (value ignored)
        WHEN 'is_null'     THEN @col + N' IS NULL'
        WHEN 'is_not_null' THEN @col + N' IS NOT NULL'

        -- Comparison (dates in ISO format, numeric strings)
        WHEN 'gt'  THEN @col + N' > N''' + @escaped + N''''
        WHEN 'gte' THEN @col + N' >= N''' + @escaped + N''''
        WHEN 'lt'  THEN @col + N' < N''' + @escaped + N''''
        WHEN 'lte' THEN @col + N' <= N''' + @escaped + N''''

        -- Regex / SQL pattern (PATINDEX)
        WHEN 'regex'     THEN N'PATINDEX(N''' + @escaped + N''', ' + @col + N') > 0'
        WHEN 'not_regex' THEN N'PATINDEX(N''' + @escaped + N''', ' + @col + N') = 0'

        ELSE N'1=0 /* unknown operator: ' + @operator + N' */'
    END;

    -- IN / NOT IN: value is comma-separated list → build N'a', N'b', N'c'
    IF @operator = 'in' OR @operator = 'not_in'
    BEGIN
        DECLARE @in_list NVARCHAR(MAX) = N'';
        DECLARE @csv NVARCHAR(MAX) = @value;
        DECLARE @pos INT;
        DECLARE @item NVARCHAR(MAX);

        WHILE LEN(@csv) > 0
        BEGIN
            SET @pos = CHARINDEX(',', @csv);
            IF @pos = 0
            BEGIN
                SET @item = LTRIM(RTRIM(@csv));
                SET @csv = N'';
            END
            ELSE
            BEGIN
                SET @item = LTRIM(RTRIM(LEFT(@csv, @pos - 1)));
                SET @csv = SUBSTRING(@csv, @pos + 1, LEN(@csv));
            END

            IF LEN(@in_list) > 0
                SET @in_list = @in_list + N', ';
            SET @in_list = @in_list + N'N''' + REPLACE(@item, '''', '''''') + N'''';
        END

        IF @operator = 'in'
            SET @result = @col + N' IN (' + @in_list + N')';
        ELSE
            SET @result = @col + N' NOT IN (' + @in_list + N')';
    END;

    RETURN @result;
END;
GO

PRINT 'Created function dbo.fn_build_condition_sql';
GO


-- ============================================================================
-- PART 4: Stored procedure — sp_apply_rule
-- ============================================================================
-- Applies a pipeline rule entirely in SQL:
--   1. Read & validate the rule
--   2. Parse conditions_json → build WHERE clause using fn_build_condition_sql
--   3. Apply latest_only filter if enabled
--   4. SELECT matching row_keys into a temp table
--   5. For each step in pipeline_rule_steps, MERGE into document_step_state
--   6. Update pipeline_rules.last_applied_at/count
-- ============================================================================

CREATE OR ALTER PROCEDURE dbo.sp_apply_rule
    @rule_id UNIQUEIDENTIFIER
AS
BEGIN
    SET NOCOUNT ON;

    -- 1. Read and validate the rule
    DECLARE @name NVARCHAR(200);
    DECLARE @conditions_json NVARCHAR(MAX);
    DECLARE @group_logic NVARCHAR(3);
    DECLARE @latest_only BIT;
    DECLARE @max_matches INT;
    DECLARE @is_active BIT;

    SELECT
        @name = name,
        @conditions_json = conditions_json,
        @group_logic = group_logic,
        @latest_only = latest_only,
        @max_matches = max_matches,
        @is_active = is_active
    FROM pipeline_rules
    WHERE rule_id = @rule_id;

    IF @name IS NULL
    BEGIN
        DECLARE @id_str NVARCHAR(36) = CAST(@rule_id AS NVARCHAR(36));
        RAISERROR('Rule not found: %s', 16, 1, @id_str);
        RETURN;
    END

    IF @is_active = 0
    BEGIN
        RAISERROR('Rule is not active: %s', 16, 1, @name);
        RETURN;
    END

    -- 2. Parse conditions_json and build WHERE clause
    -- Expected JSON structure: array of condition groups
    -- [
    --   {
    --     "logic": "AND",
    --     "conditions": [
    --       { "field": "extension", "operator": "eq", "value": ".pdf" }
    --     ]
    --   }
    -- ]

    DECLARE @where_clause NVARCHAR(MAX) = N'';
    DECLARE @group_count INT;

    SELECT @group_count = COUNT(*)
    FROM OPENJSON(@conditions_json);

    IF @group_count = 0
    BEGIN
        SET @where_clause = N'1=1';
    END
    ELSE
    BEGIN
        DECLARE @g INT = 0;
        DECLARE @group_json NVARCHAR(MAX);
        DECLARE @group_inner_logic NVARCHAR(3);

        WHILE @g < @group_count
        BEGIN
            SELECT
                @group_json = JSON_QUERY(@conditions_json, '$[' + CAST(@g AS NVARCHAR(10)) + '].conditions'),
                @group_inner_logic = JSON_VALUE(@conditions_json, '$[' + CAST(@g AS NVARCHAR(10)) + '].logic');

            IF @group_inner_logic IS NULL
                SET @group_inner_logic = N'AND';

            -- Build clauses for this group
            DECLARE @group_clause NVARCHAR(MAX) = N'';
            DECLARE @cond_count INT;

            SELECT @cond_count = COUNT(*)
            FROM OPENJSON(@group_json);

            IF @cond_count = 0
            BEGIN
                SET @group_clause = N'1=1';
            END
            ELSE
            BEGIN
                DECLARE @c INT = 0;
                DECLARE @cond_field NVARCHAR(200);
                DECLARE @cond_operator NVARCHAR(50);
                DECLARE @cond_value NVARCHAR(MAX);
                DECLARE @cond_fragment NVARCHAR(MAX);

                WHILE @c < @cond_count
                BEGIN
                    SET @cond_field = JSON_VALUE(@group_json, '$[' + CAST(@c AS NVARCHAR(10)) + '].field');
                    SET @cond_operator = JSON_VALUE(@group_json, '$[' + CAST(@c AS NVARCHAR(10)) + '].operator');
                    SET @cond_value = JSON_VALUE(@group_json, '$[' + CAST(@c AS NVARCHAR(10)) + '].value');

                    SET @cond_fragment = dbo.fn_build_condition_sql(@cond_field, @cond_operator, @cond_value);

                    IF LEN(@group_clause) > 0
                        SET @group_clause = @group_clause + N' ' + @group_inner_logic + N' ';
                    SET @group_clause = @group_clause + @cond_fragment;

                    SET @c = @c + 1;
                END
            END

            -- Wrap in parens when multiple groups
            IF @group_count > 1
                SET @group_clause = N'(' + @group_clause + N')';

            IF LEN(@where_clause) > 0
                SET @where_clause = @where_clause + N' ' + @group_logic + N' ';
            SET @where_clause = @where_clause + @group_clause;

            SET @g = @g + 1;
        END
    END

    -- 3. Latest-only filter
    DECLARE @latest_filter NVARCHAR(MAX) = N'';
    IF @latest_only = 1
    BEGIN
        SET @latest_filter = N' AND (
            dm.[doc_version] IS NULL
            OR NOT EXISTS (
                SELECT 1 FROM [document_metadata] d2
                WHERE d2.[doc_base_key] = dm.[doc_base_key]
                  AND d2.[doc_version_num] > dm.[doc_version_num]
            )
        )';
    END

    -- 4. Build and execute dynamic SQL to collect matching row_keys
    CREATE TABLE #matched_keys (row_key NVARCHAR(100) NOT NULL PRIMARY KEY);

    DECLARE @select_sql NVARCHAR(MAX);
    IF @max_matches IS NOT NULL AND @max_matches > 0
    BEGIN
        SET @select_sql = N'INSERT INTO #matched_keys (row_key) '
            + N'SELECT TOP(' + CAST(@max_matches AS NVARCHAR(20)) + N') dm.row_key '
            + N'FROM document_metadata dm '
            + N'WHERE ' + @where_clause + @latest_filter
            + N' ORDER BY dm.[row_key]';
    END
    ELSE
    BEGIN
        SET @select_sql = N'INSERT INTO #matched_keys (row_key) '
            + N'SELECT dm.row_key '
            + N'FROM document_metadata dm '
            + N'WHERE ' + @where_clause + @latest_filter;
    END

    EXEC sp_executesql @select_sql;

    DECLARE @matched_count INT;
    SELECT @matched_count = COUNT(*) FROM #matched_keys;

    -- 5. For each step in pipeline_rule_steps, MERGE into document_step_state
    DECLARE @cur_step_id NVARCHAR(50);
    DECLARE @cur_step_config NVARCHAR(MAX);

    DECLARE step_cursor CURSOR LOCAL FAST_FORWARD FOR
        SELECT prs.step_id, prs.step_config
        FROM pipeline_rule_steps prs
        INNER JOIN pipeline_steps ps ON prs.step_id = ps.step_id
        WHERE prs.rule_id = @rule_id
        ORDER BY ps.display_order;

    OPEN step_cursor;
    FETCH NEXT FROM step_cursor INTO @cur_step_id, @cur_step_config;

    WHILE @@FETCH_STATUS = 0
    BEGIN
        MERGE document_step_state AS tgt
        USING (
            SELECT mk.row_key, @cur_step_id AS step_id
            FROM #matched_keys mk
        ) AS src
        ON tgt.row_key = src.row_key AND tgt.step_id = src.step_id
        WHEN MATCHED THEN
            UPDATE SET
                should_run = 1,
                is_done = 0,
                error = NULL,
                config = ISNULL(@cur_step_config, tgt.config),
                stopped = 0,
                rule_id = @rule_id,
                queued_at = NULL,
                completed_at = NULL
        WHEN NOT MATCHED THEN
            INSERT (row_key, step_id, should_run, is_done, error, config, stopped, rule_id)
            VALUES (src.row_key, src.step_id, 1, 0, NULL, @cur_step_config, 0, @rule_id);

        FETCH NEXT FROM step_cursor INTO @cur_step_id, @cur_step_config;
    END

    CLOSE step_cursor;
    DEALLOCATE step_cursor;

    -- 6. Update rule metadata
    UPDATE pipeline_rules
    SET last_applied_at = SYSDATETIMEOFFSET(),
        last_applied_count = @matched_count,
        updated_at = SYSDATETIMEOFFSET()
    WHERE rule_id = @rule_id;

    DROP TABLE #matched_keys;

    PRINT 'Applied rule "' + @name + '": ' + CAST(@matched_count AS NVARCHAR(20)) + ' documents matched';

    -- Return matched_count as a result set (for TypeScript callers reading recordset)
    SELECT @matched_count AS matched_count;

    -- Also return as procedure return value
    RETURN @matched_count;
END;
GO

PRINT 'Created procedure dbo.sp_apply_rule';
GO


-- ============================================================================
-- PART 5: Trigger — trg_step_state_enqueue
-- ============================================================================
-- Fires on INSERT/UPDATE on document_step_state.
-- Evaluates DAG dependencies and enqueues steps that are ready to run.
-- Then makes a best-effort HTTP POST to the bridge function.
-- ============================================================================

CREATE OR ALTER TRIGGER trg_step_state_enqueue
ON document_step_state
AFTER INSERT, UPDATE
AS
BEGIN
    SET NOCOUNT ON;

    -- Prevent recursive invocations (this trigger updates document_step_state,
    -- which would fire itself again).  Issue 1.1.
    IF TRIGGER_NESTLEVEL() > 1 RETURN;

    -- Collect distinct row_keys from the affected rows
    -- (inserted table contains the new/updated rows)
    DECLARE @affected_keys TABLE (row_key NVARCHAR(100) NOT NULL PRIMARY KEY);
    INSERT INTO @affected_keys (row_key)
    SELECT DISTINCT row_key FROM inserted;

    -- Find steps that are ready to be enqueued:
    --   should_run = 1, is_done = 0, error IS NULL, stopped = 0, queued_at IS NULL
    --   AND all dependencies are satisfied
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
      -- All dependencies must be satisfied
      AND NOT EXISTS (
          SELECT 1
          FROM pipeline_step_dependencies dep
          LEFT JOIN document_step_state dep_state
              ON dep_state.row_key = dss.row_key
             AND dep_state.step_id = dep.depends_on
          WHERE dep.step_id = dss.step_id
            AND (
                -- Any dependency with stopped=1 blocks downstream
                (dep_state.stopped = 1)
                OR
                -- Hard dependency: blocks unless is_done=1 OR no state row exists (step was skipped)
                (dep.is_hard = 1 AND dep_state.row_key IS NOT NULL AND dep_state.is_done = 0)
                OR
                -- Soft dependency: blocks only if explicitly requested but not yet done
                (dep.is_hard = 0 AND dep_state.row_key IS NOT NULL AND dep_state.should_run = 1 AND dep_state.is_done = 0)
            )
      )
      -- Not already in pipeline_queue and unprocessed
      AND NOT EXISTS (
          SELECT 1
          FROM pipeline_queue pq
          WHERE pq.row_key = dss.row_key
            AND pq.step_id = dss.step_id
            AND pq.processed_at IS NULL
      );

    -- Mark steps that are permanently blocked by a stopped upstream dependency.
    -- Without this, downstream steps remain in should_run=1 / is_done=0 limbo
    -- forever — never enqueued, never errored, never completed.  Issue 1.5.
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

    -- If nothing is ready, exit early before doing any updates.
    IF NOT EXISTS (SELECT 1 FROM @ready) RETURN;

    -- Enqueue qualifying rows
    INSERT INTO pipeline_queue (row_key, step_id)
    SELECT row_key, step_id FROM @ready;

    UPDATE dss
    SET dss.queued_at = SYSDATETIMEOFFSET()
    FROM document_step_state dss
    INNER JOIN @ready r ON dss.row_key = r.row_key AND dss.step_id = r.step_id;

    -- Best-effort HTTP POST to bridge function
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
        -- Silently swallow errors -- pipeline_queue entries are the durable record.
        -- Daily reconciliation will catch up if the HTTP call fails.
        DECLARE @err_msg NVARCHAR(4000) = ERROR_MESSAGE();
    END CATCH;
END;
GO

PRINT 'Created trigger trg_step_state_enqueue on document_step_state';
GO


-- ============================================================================
-- PART 6: Drop old objects
-- ============================================================================
-- Order: trigger → filtered indexes → staging tables → output tables → columns
-- All guarded with IF EXISTS for idempotency.
-- ============================================================================

-- ── 6a. Drop old trigger on document_metadata ──

DROP TRIGGER IF EXISTS trg_pipeline_enqueue;
GO
PRINT 'Dropped trigger trg_pipeline_enqueue (if existed)';
GO

-- ── 6b. Drop filtered indexes on document_metadata ──

DROP INDEX IF EXISTS idx_dm_extraction_pending ON document_metadata;
DROP INDEX IF EXISTS idx_dm_chunking_pending ON document_metadata;
DROP INDEX IF EXISTS idx_dm_embedding_pending ON document_metadata;
DROP INDEX IF EXISTS idx_dm_field_extraction_pending ON document_metadata;
GO
PRINT 'Dropped old filtered indexes on document_metadata (if existed)';
GO

-- ── 6c. Drop old staging tables ──

DROP TABLE IF EXISTS extraction_queue;
DROP TABLE IF EXISTS chunking_queue;
DROP TABLE IF EXISTS embedding_queue;
DROP TABLE IF EXISTS field_extraction_queue;
GO
PRINT 'Dropped old staging tables (if existed)';
GO

-- ── 6d. Drop old output tables ──

DROP TABLE IF EXISTS document_extractions;
DROP TABLE IF EXISTS document_chunks;
DROP TABLE IF EXISTS document_embeddings;
DROP TABLE IF EXISTS document_field_extractions;
GO
PRINT 'Dropped old output tables (if existed)';
GO

-- ── 6e. Drop old columns from document_metadata ──
-- Must drop default constraints first, then the columns.

-- Helper: drop a default constraint on a column if it exists
DECLARE @drop_defaults NVARCHAR(MAX) = N'';

SELECT @drop_defaults = @drop_defaults +
    N'ALTER TABLE document_metadata DROP CONSTRAINT ' + QUOTENAME(dc.name) + N'; '
FROM sys.default_constraints dc
JOIN sys.columns c ON dc.parent_object_id = c.object_id AND dc.parent_column_id = c.column_id
WHERE c.object_id = OBJECT_ID('document_metadata')
  AND c.name IN (
      'extraction_should', 'extraction_done', 'extraction_error',
      'chunking_should', 'chunking_done', 'chunking_error',
      'embedding_should', 'embedding_done', 'embedding_error',
      'field_extraction_should', 'field_extraction_done', 'field_extraction_error',
      'field_extraction_stopped', 'field_extraction_config'
  );

IF LEN(@drop_defaults) > 0
    EXEC sp_executesql @drop_defaults;
GO

-- Now drop the columns themselves
IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'extraction_should'
)
BEGIN
    ALTER TABLE document_metadata DROP COLUMN
        extraction_should, extraction_done, extraction_error;
    PRINT 'Dropped extraction columns from document_metadata';
END
GO

IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'chunking_should'
)
BEGIN
    ALTER TABLE document_metadata DROP COLUMN
        chunking_should, chunking_done, chunking_error;
    PRINT 'Dropped chunking columns from document_metadata';
END
GO

IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'embedding_should'
)
BEGIN
    ALTER TABLE document_metadata DROP COLUMN
        embedding_should, embedding_done, embedding_error;
    PRINT 'Dropped embedding columns from document_metadata';
END
GO

IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('document_metadata') AND name = 'field_extraction_should'
)
BEGIN
    ALTER TABLE document_metadata DROP COLUMN
        field_extraction_should, field_extraction_done, field_extraction_error,
        field_extraction_stopped, field_extraction_config;
    PRINT 'Dropped field_extraction columns from document_metadata';
END
GO

PRINT 'Migration 007 complete';
