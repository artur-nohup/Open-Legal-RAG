-- 025: Reduce pipeline bridge HTTP timeout from 30s to 2s
--
-- The bridge HTTP endpoint now acts as a thin proxy: it drops a wakeup message
-- into the bridge-signal queue and returns immediately (< 100ms). The 30s
-- timeout was needed when the endpoint did all processing synchronously. With
-- the new queue-triggered pattern, 2s is plenty for a warm instance. Cold start
-- timeouts are harmless: rows are already in pipeline_queue and the next
-- trigger or daily reconciliation picks them up.
--
-- No schema changes -- only the trigger is recreated with @timeout = 2.
--
-- NOTE: sp_sync_all_rules and sp_rerun_steps also call the bridge with
-- @timeout = 30. These are large stored procedures and are NOT recreated here
-- to avoid fragility. Update them separately if desired -- the bridge will
-- still work correctly with the 30s timeout (it just returns faster now).
--
-- Run: sqlcmd -S REDACTED.database.windows.net -d datamanager \
--             -U REDACTED -P '...' -i 025_bridge_signal_trigger.sql

PRINT '=== Migration 025: Reduce bridge HTTP timeout ===';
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

    -- Fire-and-forget HTTP call to the bridge proxy.
    -- The proxy drops a wakeup message into bridge-signal and returns in < 100ms.
    -- Timeout reduced from 30s to 2s since no heavy processing happens here.
    BEGIN TRY
        DECLARE @response NVARCHAR(MAX);
        DECLARE @url NVARCHAR(MAX) = N'https://REDACTED.azurewebsites.net/api/pipeline-enqueue';
        DECLARE @payload NVARCHAR(MAX) = N'{"source":"sql_trigger"}';
        EXEC sp_invoke_external_rest_endpoint
            @url     = @url,
            @method  = 'POST',
            @payload = @payload,
            @timeout = 2,
            @response = @response OUTPUT;
    END TRY
    BEGIN CATCH
        DECLARE @err_msg NVARCHAR(4000) = ERROR_MESSAGE();
    END CATCH;
END;
GO

PRINT 'Recreated trigger trg_step_state_enqueue with @timeout = 2';
GO

PRINT '=== Migration 025 complete ===';
GO
