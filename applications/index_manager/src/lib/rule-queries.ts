import { sql, getPool } from "./db";
import { stripSqlComments } from "./sql-validation";
import { getLegacyRuleError } from "./rule-match-sql";
import type {
  Rule,
  RuleStep,
  PipelineStep as PipelineStepRow,
  SyncResult,
  RerunResult,
  RuleVersion,
  RuleSqlMode,
} from "./types";

type RuleRow = {
  rule_id: string;
  name: string;
  description: string | null;
  match_sql: string | null;
  where_sql: string | null;
  rule_sql_mode: RuleSqlMode;
  priority: number;
  is_active: boolean | number;
  version_num?: number;
  created_at: Date | string;
  updated_at: Date | string;
};

type RuleVersionRow = {
  version_id: number;
  rule_id: string;
  version_num: number;
  name: string;
  description: string | null;
  match_sql: string | null;
  where_sql: string | null;
  rule_sql_mode: RuleSqlMode;
  priority: number;
  is_active: boolean | number;
  steps_json: string | null;
  created_at: Date | string;
};

const DEFAULT_BRIDGE_WAKE_TIMEOUT_SECONDS = 15;
const MIN_BRIDGE_WAKE_TIMEOUT_SECONDS = 2;
const STEP_OUTPUT_COMPLETED_AT_SQL = `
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
`;

function isSelectRule(mode: RuleSqlMode): boolean {
  return mode === "select_v1";
}

function assertEditableRule(rule: Pick<Rule, "rule_sql_mode">): void {
  if (!isSelectRule(rule.rule_sql_mode)) {
    throw new Error(getLegacyRuleError());
  }
}

function getBridgeWakeTimeoutSeconds(): number {
  const parsed = Number.parseInt(
    process.env.BRIDGE_WAKE_TIMEOUT_SECONDS || "",
    10
  );

  if (!Number.isFinite(parsed)) {
    return DEFAULT_BRIDGE_WAKE_TIMEOUT_SECONDS;
  }

  return Math.max(MIN_BRIDGE_WAKE_TIMEOUT_SECONDS, parsed);
}

function buildDesiredStateSql(targetDocsTable: string): string {
  return `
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
          FROM ${targetDocsTable} td
          WHERE td.row_key = rmr.row_key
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
  `;
}

function buildRefreshAndResetSql(targetDocsTable: string): string {
  return `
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
        INNER JOIN #all_steps ast ON ast.step_id = ds.step_id
        LEFT JOIN (
          ${STEP_OUTPUT_COMPLETED_AT_SQL}
        ) dso ON dso.row_key = ds.row_key AND dso.step_id = ds.step_id
        WHERE ds.enabled = 1
          AND NOT EXISTS (
            SELECT 1
            FROM document_step_state dss
            WHERE dss.row_key = ds.row_key AND dss.step_id = ds.step_id
          );

        UPDATE dss
        SET dss.config = CASE WHEN ds.row_key IS NOT NULL THEN ds.config ELSE dss.config END,
            dss.rule_id = CASE WHEN ds.row_key IS NOT NULL THEN ds.rule_id ELSE dss.rule_id END,
            dss.should_run = CASE WHEN ds.enabled = 1 THEN 1 ELSE 0 END
        FROM document_step_state dss
        INNER JOIN ${targetDocsTable} td ON td.row_key = dss.row_key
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
        INNER JOIN #all_steps ast ON ast.step_id = dss.step_id
        WHERE ds.enabled = 1;

        SET @reset_count = @@ROWCOUNT;

        INSERT INTO pipeline_queue (row_key, step_id)
        SELECT dss.row_key, dss.step_id
        FROM document_step_state dss
        INNER JOIN ${targetDocsTable} td ON td.row_key = dss.row_key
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
                dep_state.stopped = 1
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

        SET @queued_count = @@ROWCOUNT;

        UPDATE dss
        SET dss.queued_at = SYSDATETIMEOFFSET()
        FROM document_step_state dss
        INNER JOIN ${targetDocsTable} td ON td.row_key = dss.row_key
        INNER JOIN #all_steps ast ON ast.step_id = dss.step_id
        INNER JOIN pipeline_queue pq
          ON pq.row_key = dss.row_key
         AND pq.step_id = dss.step_id
        WHERE dss.queued_at IS NULL
          AND pq.processed_at IS NULL;
  `;
}

// ── List Rules ──

export async function listRules(): Promise<Rule[]> {
  const pool = await getPool();

  const rulesResult = await pool.request().query(`
    SELECT
      r.rule_id,
      r.name,
      r.description,
      r.match_sql,
      r.where_sql,
      r.rule_sql_mode,
      r.priority,
      r.is_active,
      r.created_at,
      r.updated_at,
      COALESCE(v.max_version, 0) AS version_num
    FROM pipeline_rules r
    LEFT JOIN (
      SELECT rule_id, MAX(version_num) AS max_version
      FROM pipeline_rule_versions
      GROUP BY rule_id
    ) v ON r.rule_id = v.rule_id
    ORDER BY r.priority ASC, r.created_at ASC
  `);

  const stepsResult = await pool.request().query(`
    SELECT rule_id, step_id, step_config, enabled
    FROM pipeline_rule_steps
  `);

  const stepsByRuleId = new Map<string, RuleStep[]>();
  for (const row of stepsResult.recordset) {
    const ruleId = String(row.rule_id);
    if (!stepsByRuleId.has(ruleId)) {
      stepsByRuleId.set(ruleId, []);
    }
    stepsByRuleId.get(ruleId)!.push({
      step_id: row.step_id,
      step_config: row.step_config ? JSON.parse(row.step_config) : null,
      enabled: !!row.enabled,
    });
  }

  return rulesResult.recordset.map((row: RuleRow) =>
    rowToRule(row, stepsByRuleId.get(row.rule_id) ?? [])
  );
}

// ── Get Rule ──

export async function getRule(id: string): Promise<Rule | null> {
  const pool = await getPool();
  const request = pool.request();
  request.input("rule_id", sql.UniqueIdentifier, id);
  const result = await request.query(`
    SELECT
      r.rule_id,
      r.name,
      r.description,
      r.match_sql,
      r.where_sql,
      r.rule_sql_mode,
      r.priority,
      r.is_active,
      r.created_at,
      r.updated_at,
      COALESCE(v.max_version, 0) AS version_num
    FROM pipeline_rules r
    LEFT JOIN (
      SELECT rule_id, MAX(version_num) AS max_version
      FROM pipeline_rule_versions
      GROUP BY rule_id
    ) v ON r.rule_id = v.rule_id
    WHERE r.rule_id = @rule_id
  `);

  if (result.recordset.length === 0) return null;

  const steps = await getRuleSteps(pool, id);
  return rowToRule(result.recordset[0] as RuleRow, steps);
}

// ── Create Rule ──

export async function createRule(rule: {
  name: string;
  description: string;
  match_sql: string;
  priority: number;
  is_active: boolean;
  steps: RuleStep[];
}): Promise<Rule> {
  const pool = await getPool();
  const transaction = pool.transaction();
  await transaction.begin();

  try {
    const request = transaction.request();
    request.input("name", sql.NVarChar, rule.name);
    request.input("description", sql.NVarChar, rule.description);
    request.input("match_sql", sql.NVarChar, rule.match_sql);
    request.input("rule_sql_mode", sql.NVarChar(20), "select_v1");
    request.input("priority", sql.Int, rule.priority);
    request.input("is_active", sql.Bit, rule.is_active ? 1 : 0);

    const insertResult = await request.query(`
      INSERT INTO pipeline_rules (name, description, match_sql, where_sql, rule_sql_mode, priority, is_active)
      OUTPUT INSERTED.rule_id
      VALUES (@name, @description, @match_sql, NULL, @rule_sql_mode, @priority, @is_active)
    `);

    const ruleId = String(insertResult.recordset[0].rule_id);

    for (const step of rule.steps) {
      const stepReq = transaction.request();
      stepReq.input("rule_id", sql.UniqueIdentifier, ruleId);
      stepReq.input("step_id", sql.NVarChar(50), step.step_id);
      stepReq.input(
        "step_config",
        sql.NVarChar,
        step.step_config != null
          ? (typeof step.step_config === "string" ? step.step_config : JSON.stringify(step.step_config))
          : null
      );
      stepReq.input("enabled", sql.Bit, step.enabled ? 1 : 0);
      await stepReq.query(`
        INSERT INTO pipeline_rule_steps (rule_id, step_id, step_config, enabled)
        VALUES (@rule_id, @step_id, @step_config, @enabled)
      `);
    }

    await createRuleVersion(ruleId, transaction);
    await transaction.commit();

    return (await getRule(ruleId))!;
  } catch (error) {
    await transaction.rollback();
    throw error;
  }
}

// ── Update Rule ──

export async function updateRule(
  id: string,
  updates: {
    name?: string;
    description?: string;
    match_sql?: string;
    priority?: number;
    is_active?: boolean;
    steps?: RuleStep[];
  }
): Promise<Rule | null> {
  const existing = await getRule(id);
  if (!existing) return null;
  if (!updates.match_sql) {
    assertEditableRule(existing);
  }

  const pool = await getPool();
  const transaction = pool.transaction();
  await transaction.begin();

  try {
    const setClauses: string[] = [];
    const request = transaction.request();
    request.input("rule_id", sql.UniqueIdentifier, id);

    if (updates.name !== undefined) {
      setClauses.push("name = @name");
      request.input("name", sql.NVarChar, updates.name);
    }
    if (updates.description !== undefined) {
      setClauses.push("description = @description");
      request.input("description", sql.NVarChar, updates.description);
    }
    if (updates.match_sql !== undefined) {
      setClauses.push("match_sql = @match_sql");
      request.input("match_sql", sql.NVarChar, updates.match_sql);
      setClauses.push("rule_sql_mode = @rule_sql_mode");
      request.input("rule_sql_mode", sql.NVarChar(20), "select_v1");
    }
    if (updates.priority !== undefined) {
      setClauses.push("priority = @priority");
      request.input("priority", sql.Int, updates.priority);
    }
    if (updates.is_active !== undefined) {
      setClauses.push("is_active = @is_active");
      request.input("is_active", sql.Bit, updates.is_active ? 1 : 0);
    }

    if (setClauses.length > 0) {
      setClauses.push("updated_at = SYSDATETIMEOFFSET()");
      await request.query(`
        UPDATE pipeline_rules
        SET ${setClauses.join(", ")}
        WHERE rule_id = @rule_id
      `);
    }

    if (updates.steps !== undefined) {
      const delReq = transaction.request();
      delReq.input("rule_id", sql.UniqueIdentifier, id);
      await delReq.query(`DELETE FROM pipeline_rule_steps WHERE rule_id = @rule_id`);

      for (const step of updates.steps) {
        const stepReq = transaction.request();
        stepReq.input("rule_id", sql.UniqueIdentifier, id);
        stepReq.input("step_id", sql.NVarChar(50), step.step_id);
        stepReq.input(
          "step_config",
          sql.NVarChar,
          step.step_config != null
            ? (typeof step.step_config === "string" ? step.step_config : JSON.stringify(step.step_config))
            : null
        );
        stepReq.input("enabled", sql.Bit, step.enabled ? 1 : 0);
        await stepReq.query(`
          INSERT INTO pipeline_rule_steps (rule_id, step_id, step_config, enabled)
          VALUES (@rule_id, @step_id, @step_config, @enabled)
        `);
      }
    }

    const substantiveChange =
      updates.name !== undefined ||
      updates.description !== undefined ||
      updates.match_sql !== undefined ||
      updates.priority !== undefined ||
      updates.steps !== undefined;

    if (substantiveChange) {
      await createRuleVersion(id, transaction);
    }

    await transaction.commit();
    return await getRule(id);
  } catch (error) {
    await transaction.rollback();
    throw error;
  }
}

// ── Delete Rule ──

export async function deleteRule(id: string): Promise<boolean> {
  const pool = await getPool();
  const transaction = pool.transaction();
  await transaction.begin();

  try {
    const stateReq = transaction.request();
    stateReq.input("rule_id", sql.UniqueIdentifier, id);
    await stateReq.query(`DELETE FROM document_step_state WHERE rule_id = @rule_id`);

    const deleteReq = transaction.request();
    deleteReq.input("rule_id", sql.UniqueIdentifier, id);
    const result = await deleteReq.query(`DELETE FROM pipeline_rules WHERE rule_id = @rule_id`);

    await transaction.commit();
    return result.rowsAffected[0] > 0;
  } catch (error) {
    await transaction.rollback();
    throw error;
  }
}

// ── Sync All Rules ──

export async function syncAllRules(): Promise<SyncResult> {
  const pool = await getPool();
  const [spResult, legacyResult] = await Promise.all([
    pool.request().execute("sp_sync_all_rules"),
    pool.request().query(`
      SELECT COUNT(*) AS legacy_blocked
      FROM pipeline_rules
      WHERE is_active = 1
        AND rule_sql_mode = 'legacy_where'
    `),
  ]);

  const row = spResult.recordset?.[0];
  return {
    new_queued: row?.new_queued ?? 0,
    already_done: row?.already_done ?? 0,
    cancelled: row?.cancelled ?? 0,
    legacy_blocked: legacyResult.recordset?.[0]?.legacy_blocked ?? 0,
  };
}

// ── Re-run Steps ──

export async function rerunSteps(ruleId: string, stepIds: string[]): Promise<RerunResult> {
  const rule = await getRule(ruleId);
  if (!rule) {
    throw new Error("Rule not found");
  }
  if (!isSelectRule(rule.rule_sql_mode)) {
    throw new Error(getLegacyRuleError());
  }

  const pool = await getPool();
  const request = pool.request();
  request.input("rule_id", sql.UniqueIdentifier, ruleId);
  request.input("step_ids_csv", sql.NVarChar, stepIds.join(","));
  const result = await request.execute("sp_rerun_steps");
  return { reset_count: result.recordset?.[0]?.reset_count ?? 0 };
}

export async function rerunErroredSteps(
  ruleId: string,
  stepIds: string[]
): Promise<{ reset_count: number; errored_docs: number; queued_count: number }> {
  const rule = await getRule(ruleId);
  if (!rule) {
    throw new Error("Rule not found");
  }
  if (!isSelectRule(rule.rule_sql_mode)) {
    throw new Error(getLegacyRuleError());
  }

  const pool = await getPool();
  const request = pool.request();
  request.input("rule_id", sql.UniqueIdentifier, ruleId);
  request.input("step_ids_csv", sql.NVarChar, stepIds.join(","));

  const result = await request.query(`
    SET NOCOUNT ON;

    DECLARE @reset_count INT = 0;
    DECLARE @queued_count INT = 0;

    CREATE TABLE #selected_steps (step_id NVARCHAR(50) NOT NULL PRIMARY KEY);
    INSERT INTO #selected_steps (step_id)
    SELECT LTRIM(RTRIM(value))
    FROM STRING_SPLIT(@step_ids_csv, ',')
    WHERE LTRIM(RTRIM(value)) <> '';

    CREATE TABLE #errored_docs (row_key NVARCHAR(100) NOT NULL PRIMARY KEY);
    INSERT INTO #errored_docs (row_key)
    SELECT DISTINCT dss.row_key
    FROM document_step_state dss
    INNER JOIN #selected_steps ss ON ss.step_id = dss.step_id
    WHERE dss.rule_id = @rule_id
      AND dss.error IS NOT NULL
      AND dss.should_run = 1;

    DECLARE @errored_docs INT = @@ROWCOUNT;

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

    IF @errored_docs > 0
    BEGIN
      BEGIN TRY
        DISABLE TRIGGER trg_step_state_enqueue ON document_step_state;
      END TRY
      BEGIN CATCH
        PRINT 'Warning: could not disable trigger: ' + ERROR_MESSAGE();
      END CATCH;

      BEGIN TRY
        ${buildDesiredStateSql("#errored_docs")}
        ${buildRefreshAndResetSql("#errored_docs")}

        BEGIN TRY
          ENABLE TRIGGER trg_step_state_enqueue ON document_step_state;
        END TRY
        BEGIN CATCH
          PRINT 'Warning: could not re-enable trigger: ' + ERROR_MESSAGE();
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
      END CATCH;
    END

    SELECT @reset_count AS reset_count,
           @errored_docs AS errored_docs,
           @queued_count AS queued_count;
  `);

  const row = result.recordset?.[0] as
    | { reset_count?: number; errored_docs?: number; queued_count?: number }
    | undefined;

  return {
    reset_count: row?.reset_count ?? 0,
    errored_docs: row?.errored_docs ?? 0,
    queued_count: row?.queued_count ?? 0,
  };
}

export async function rerunErroredStepsGlobal(
  stepIds: string[]
): Promise<{ reset_count: number; errored_docs: number; queued_count: number }> {
  const pool = await getPool();
  const request = pool.request();
  request.input("step_ids_csv", sql.NVarChar, stepIds.join(","));

  const result = await request.query(`
    SET NOCOUNT ON;

    DECLARE @reset_count INT = 0;
    DECLARE @queued_count INT = 0;

    CREATE TABLE #selected_steps (step_id NVARCHAR(50) NOT NULL PRIMARY KEY);
    INSERT INTO #selected_steps (step_id)
    SELECT LTRIM(RTRIM(value))
    FROM STRING_SPLIT(@step_ids_csv, ',')
    WHERE LTRIM(RTRIM(value)) <> '';

    CREATE TABLE #errored_doc_rules (
      rule_id UNIQUEIDENTIFIER NOT NULL,
      row_key NVARCHAR(100) NOT NULL,
      PRIMARY KEY (rule_id, row_key)
    );
    INSERT INTO #errored_doc_rules (rule_id, row_key)
    SELECT DISTINCT dss.rule_id, dss.row_key
    FROM document_step_state dss
    INNER JOIN #selected_steps ss ON ss.step_id = dss.step_id
    INNER JOIN pipeline_rules r ON r.rule_id = dss.rule_id
    WHERE dss.error IS NOT NULL
      AND dss.should_run = 1
      AND r.rule_sql_mode = 'select_v1';

    DECLARE @errored_docs INT = @@ROWCOUNT;

    CREATE TABLE #errored_docs (row_key NVARCHAR(100) NOT NULL PRIMARY KEY);
    INSERT INTO #errored_docs (row_key)
    SELECT DISTINCT row_key
    FROM #errored_doc_rules;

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

    IF @errored_docs > 0
    BEGIN
      BEGIN TRY
        DISABLE TRIGGER trg_step_state_enqueue ON document_step_state;
      END TRY
      BEGIN CATCH
        PRINT 'Warning: could not disable trigger: ' + ERROR_MESSAGE();
      END CATCH;

      BEGIN TRY
        ${buildDesiredStateSql("#errored_docs")}
        ${buildRefreshAndResetSql("#errored_docs")}

        BEGIN TRY
          ENABLE TRIGGER trg_step_state_enqueue ON document_step_state;
        END TRY
        BEGIN CATCH
          PRINT 'Warning: could not re-enable trigger: ' + ERROR_MESSAGE();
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
      END CATCH;
    END

    SELECT @reset_count AS reset_count,
           @errored_docs AS errored_docs,
           @queued_count AS queued_count;
  `);

  const row = result.recordset?.[0] as
    | { reset_count?: number; errored_docs?: number; queued_count?: number }
    | undefined;

  return {
    reset_count: row?.reset_count ?? 0,
    errored_docs: row?.errored_docs ?? 0,
    queued_count: row?.queued_count ?? 0,
  };
}

export async function wakePipelineBridge(): Promise<{
  wakeup_sent: boolean;
  status?: number;
  error?: string;
}> {
  const wakeTimeoutSeconds = getBridgeWakeTimeoutSeconds();

  try {
    const pool = await getPool();
    const dbResult = await pool.request().query(`
      DECLARE @response NVARCHAR(MAX);
      EXEC sp_invoke_external_rest_endpoint
        @url        = N'https://REDACTED.queue.core.windows.net/bridge-signal/messages',
        @method     = 'POST',
        @headers    = N'{"content-type":"application/xml","x-ms-version":"2020-04-08","accept":"application/xml"}',
        @payload    = N'<QueueMessage><MessageText></MessageText></QueueMessage>',
        @timeout    = ${wakeTimeoutSeconds},
        @credential = [https://REDACTED.queue.core.windows.net],
        @response   = @response OUTPUT;
      SELECT @response AS response;
    `);

    const responseText = String(dbResult.recordset?.[0]?.response ?? "");
    const isCreated = responseText.includes('code="201"');
    if (isCreated) {
      return { wakeup_sent: true, status: 201 };
    }
  } catch {
    // Fall through to HTTP fallback.
  }

  const url = process.env.BRIDGE_FUNCTION_URL;
  if (!url) {
    return {
      wakeup_sent: false,
      error: "Bridge wake failed via DB signal and BRIDGE_FUNCTION_URL is not configured",
    };
  }

  try {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
      signal: AbortSignal.timeout(wakeTimeoutSeconds * 1000),
    });

    if (!res.ok) {
      const body = (await res.text()).slice(0, 500);
      return {
        wakeup_sent: false,
        status: res.status,
        error: body || `Bridge wake call failed with HTTP ${res.status}`,
      };
    }

    return { wakeup_sent: true, status: res.status };
  } catch (error) {
    const timeoutError =
      error instanceof Error &&
      (error.name === "AbortError" || error.name === "TimeoutError");

    return {
      wakeup_sent: false,
      error: timeoutError
        ? `Bridge wake call timed out after ${wakeTimeoutSeconds}s`
        : error instanceof Error
          ? error.message
          : "Bridge wake call failed",
    };
  }
}

// ── Validate Match SQL ──

export async function validateMatchSql(
  matchSql: string
): Promise<{ valid: boolean; error?: string; matched_count?: number }> {
  const pool = await getPool();
  const request = pool.request();
  request.input("match_sql", sql.NVarChar, stripSqlComments(matchSql));
  const result = await request.execute("sp_validate_match_sql");
  const recordsets = result.recordsets as sql.IRecordSet<Record<string, unknown>>[];
  const lastRecordset = recordsets[recordsets.length - 1];
  const row = lastRecordset?.[0] as
    | { valid?: number; error?: string; matched_count?: number }
    | undefined;
  return {
    valid: !!row?.valid,
    error: row?.error || undefined,
    matched_count: row?.matched_count ?? undefined,
  };
}

export async function countRuleMatchesSql(matchSql: string): Promise<number> {
  const result = await validateMatchSql(matchSql);
  return result.valid ? result.matched_count ?? 0 : 0;
}

// ── Version CRUD ──

export async function createRuleVersion(
  ruleId: string,
  txn?: InstanceType<typeof sql.Transaction>
): Promise<void> {
  const makeRequest = txn
    ? () => txn.request()
    : async () => (await getPool()).request();

  const ruleReq = await makeRequest();
  ruleReq.input("rule_id", sql.UniqueIdentifier, ruleId);
  const ruleResult = await ruleReq.query(`
    SELECT rule_id, name, description, match_sql, where_sql, rule_sql_mode, priority, is_active
    FROM pipeline_rules
    WHERE rule_id = @rule_id
  `);
  if (ruleResult.recordset.length === 0) return;
  const rule = ruleResult.recordset[0];

  const stepsReq = await makeRequest();
  stepsReq.input("rule_id", sql.UniqueIdentifier, ruleId);
  const stepsResult = await stepsReq.query(`
    SELECT step_id, step_config, enabled
    FROM pipeline_rule_steps
    WHERE rule_id = @rule_id
  `);
  const steps = stepsResult.recordset.map((row) => ({
    step_id: row.step_id,
    step_config: row.step_config ? JSON.parse(row.step_config) : null,
    enabled: !!row.enabled,
  }));

  const versionReq = await makeRequest();
  versionReq.input("rule_id", sql.UniqueIdentifier, ruleId);
  const versionResult = await versionReq.query(`
    SELECT COALESCE(MAX(version_num), 0) + 1 AS next_version
    FROM pipeline_rule_versions
    WHERE rule_id = @rule_id
  `);
  const nextVersion = versionResult.recordset[0].next_version;

  const insertReq = await makeRequest();
  insertReq.input("rule_id", sql.UniqueIdentifier, ruleId);
  insertReq.input("version_num", sql.Int, nextVersion);
  insertReq.input("name", sql.NVarChar, rule.name);
  insertReq.input("description", sql.NVarChar, rule.description || "");
  insertReq.input("match_sql", sql.NVarChar, rule.match_sql);
  insertReq.input("where_sql", sql.NVarChar, rule.where_sql);
  insertReq.input("rule_sql_mode", sql.NVarChar(20), rule.rule_sql_mode);
  insertReq.input("priority", sql.Int, rule.priority);
  insertReq.input("is_active", sql.Bit, rule.is_active ? 1 : 0);
  insertReq.input("steps_json", sql.NVarChar, JSON.stringify(steps));
  await insertReq.query(`
    INSERT INTO pipeline_rule_versions
      (rule_id, version_num, name, description, match_sql, where_sql, rule_sql_mode, priority, is_active, steps_json)
    VALUES
      (@rule_id, @version_num, @name, @description, @match_sql, @where_sql, @rule_sql_mode, @priority, @is_active, @steps_json)
  `);
}

export async function listRuleVersions(ruleId: string): Promise<RuleVersion[]> {
  const pool = await getPool();
  const request = pool.request();
  request.input("rule_id", sql.UniqueIdentifier, ruleId);
  const result = await request.query(`
    SELECT version_id, rule_id, version_num, name, description,
           match_sql, where_sql, rule_sql_mode, priority, is_active, steps_json, created_at
    FROM pipeline_rule_versions
    WHERE rule_id = @rule_id
    ORDER BY version_num DESC
  `);

  return result.recordset.map((row: RuleVersionRow) => rowToRuleVersion(row));
}

export async function getRuleVersion(
  ruleId: string,
  versionNum: number
): Promise<RuleVersion | null> {
  const pool = await getPool();
  const request = pool.request();
  request.input("rule_id", sql.UniqueIdentifier, ruleId);
  request.input("version_num", sql.Int, versionNum);
  const result = await request.query(`
    SELECT version_id, rule_id, version_num, name, description,
           match_sql, where_sql, rule_sql_mode, priority, is_active, steps_json, created_at
    FROM pipeline_rule_versions
    WHERE rule_id = @rule_id AND version_num = @version_num
  `);

  if (result.recordset.length === 0) return null;
  return rowToRuleVersion(result.recordset[0] as RuleVersionRow);
}

export async function rollbackRule(ruleId: string, versionNum: number): Promise<Rule | null> {
  const current = await getRule(ruleId);
  if (!current) return null;
  assertEditableRule(current);

  const version = await getRuleVersion(ruleId, versionNum);
  if (!version) return null;
  if (!isSelectRule(version.rule_sql_mode)) {
    throw new Error(getLegacyRuleError());
  }

  const pool = await getPool();
  const transaction = pool.transaction();
  await transaction.begin();

  try {
    const updateReq = transaction.request();
    updateReq.input("rule_id", sql.UniqueIdentifier, ruleId);
    updateReq.input("name", sql.NVarChar, version.name);
    updateReq.input("description", sql.NVarChar, version.description);
    updateReq.input("match_sql", sql.NVarChar, version.match_sql);
    updateReq.input("rule_sql_mode", sql.NVarChar(20), version.rule_sql_mode);
    updateReq.input("priority", sql.Int, version.priority);
    updateReq.input("is_active", sql.Bit, version.is_active ? 1 : 0);
    await updateReq.query(`
      UPDATE pipeline_rules
      SET name = @name,
          description = @description,
          match_sql = @match_sql,
          rule_sql_mode = @rule_sql_mode,
          priority = @priority,
          is_active = @is_active,
          updated_at = SYSDATETIMEOFFSET()
      WHERE rule_id = @rule_id
    `);

    const delReq = transaction.request();
    delReq.input("rule_id", sql.UniqueIdentifier, ruleId);
    await delReq.query(`DELETE FROM pipeline_rule_steps WHERE rule_id = @rule_id`);

    for (const step of version.steps) {
      const stepReq = transaction.request();
      stepReq.input("rule_id", sql.UniqueIdentifier, ruleId);
      stepReq.input("step_id", sql.NVarChar(50), step.step_id);
      stepReq.input(
        "step_config",
        sql.NVarChar,
        step.step_config != null
          ? (typeof step.step_config === "string" ? step.step_config : JSON.stringify(step.step_config))
          : null
      );
      stepReq.input("enabled", sql.Bit, step.enabled ? 1 : 0);
      await stepReq.query(`
        INSERT INTO pipeline_rule_steps (rule_id, step_id, step_config, enabled)
        VALUES (@rule_id, @step_id, @step_config, @enabled)
      `);
    }

    await createRuleVersion(ruleId, transaction);
    await transaction.commit();

    return await getRule(ruleId);
  } catch (error) {
    await transaction.rollback();
    throw error;
  }
}

// ── Get Pipeline Steps ──

export async function getPipelineSteps(): Promise<PipelineStepRow[]> {
  const pool = await getPool();
  const result = await pool.request().query(`
    SELECT step_id, queue_name, display_name, display_order, is_active
    FROM pipeline_steps
    WHERE is_active = 1
    ORDER BY display_order
  `);
  return result.recordset.map((row) => ({
    step_id: row.step_id,
    queue_name: row.queue_name,
    display_name: row.display_name,
    display_order: row.display_order,
    is_active: !!row.is_active,
  }));
}

// ── Helpers ──

async function getRuleSteps(
  pool: Awaited<ReturnType<typeof getPool>>,
  ruleId: string
): Promise<RuleStep[]> {
  const request = pool.request();
  request.input("rule_id", sql.UniqueIdentifier, ruleId);
  const result = await request.query(`
    SELECT step_id, step_config, enabled
    FROM pipeline_rule_steps
    WHERE rule_id = @rule_id
  `);
  return result.recordset.map((row) => ({
    step_id: row.step_id,
    step_config: row.step_config ? JSON.parse(row.step_config) : null,
    enabled: !!row.enabled,
  }));
}

function rowToRule(row: RuleRow, steps: RuleStep[]): Rule {
  const mode = row.rule_sql_mode ?? "legacy_where";
  return {
    id: row.rule_id,
    name: row.name,
    description: row.description || "",
    match_sql: row.match_sql ?? null,
    legacy_where_sql: row.where_sql ?? null,
    rule_sql_mode: mode,
    manual_migration_required: !isSelectRule(mode),
    priority: row.priority ?? 0,
    active: !!row.is_active,
    version_num: row.version_num ?? 0,
    steps,
    created_at: row.created_at instanceof Date ? row.created_at.toISOString() : String(row.created_at),
    updated_at: row.updated_at instanceof Date ? row.updated_at.toISOString() : String(row.updated_at),
  };
}

function rowToRuleVersion(row: RuleVersionRow): RuleVersion {
  const mode = row.rule_sql_mode ?? "legacy_where";
  return {
    version_id: row.version_id,
    rule_id: row.rule_id,
    version_num: row.version_num,
    name: row.name,
    description: row.description || "",
    match_sql: row.match_sql ?? null,
    legacy_where_sql: row.where_sql ?? null,
    rule_sql_mode: mode,
    manual_migration_required: !isSelectRule(mode),
    priority: row.priority,
    is_active: !!row.is_active,
    steps: row.steps_json ? JSON.parse(row.steps_json) : [],
    created_at: row.created_at instanceof Date ? row.created_at.toISOString() : String(row.created_at),
  };
}
