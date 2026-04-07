import { getPool, sql } from "./db";

const CONTROL_ROW_ID = 1;

export interface PipelineControlState {
  table_present: boolean;
  is_halted: boolean;
  halt_reason: string | null;
  halted_by: string | null;
  halted_at: string | null;
  updated_at: string | null;
}

type PipelineControlRow = {
  is_halted: boolean | number;
  halt_reason: string | null;
  halted_by: string | null;
  halted_at: Date | string | null;
  updated_at: Date | string | null;
};

function toIsoString(value: Date | string | null | undefined): string | null {
  if (!value) return null;
  return value instanceof Date ? value.toISOString() : String(value);
}

function isMissingPipelineControlTable(error: unknown): boolean {
  return (
    error instanceof Error &&
    /Invalid object name ['"]?pipeline_control['"]?/i.test(error.message)
  );
}

function rowToState(row: PipelineControlRow): PipelineControlState {
  return {
    table_present: true,
    is_halted: !!row.is_halted,
    halt_reason: row.halt_reason ?? null,
    halted_by: row.halted_by ?? null,
    halted_at: toIsoString(row.halted_at),
    updated_at: toIsoString(row.updated_at),
  };
}

export async function getPipelineControlState(): Promise<PipelineControlState> {
  try {
    const pool = await getPool();
    const request = pool.request();
    request.input("control_id", sql.Int, CONTROL_ROW_ID);
    const result = await request.query(`
      SELECT is_halted, halt_reason, halted_by, halted_at, updated_at
      FROM pipeline_control
      WHERE control_id = @control_id
    `);

    if (result.recordset.length === 0) {
      return {
        table_present: true,
        is_halted: false,
        halt_reason: null,
        halted_by: null,
        halted_at: null,
        updated_at: null,
      };
    }

    return rowToState(result.recordset[0] as PipelineControlRow);
  } catch (error) {
    if (isMissingPipelineControlTable(error)) {
      return {
        table_present: false,
        is_halted: false,
        halt_reason: null,
        halted_by: null,
        halted_at: null,
        updated_at: null,
      };
    }

    throw error;
  }
}

export async function requirePipelineControlTable(): Promise<void> {
  const state = await getPipelineControlState();
  if (!state.table_present) {
    throw new Error(
      "pipeline_control table is missing. Apply SQL migration 039_pipeline_kill_switch.sql first."
    );
  }
}

export async function activatePipelineKillSwitch(params: {
  reason: string;
  haltedBy: string;
}): Promise<PipelineControlState> {
  await requirePipelineControlTable();

  const pool = await getPool();
  const request = pool.request();
  request.input("control_id", sql.Int, CONTROL_ROW_ID);
  request.input("is_halted", sql.Bit, 1);
  request.input("halt_reason", sql.NVarChar(500), params.reason);
  request.input("halted_by", sql.NVarChar(200), params.haltedBy);

  const result = await request.query(`
    MERGE pipeline_control AS target
    USING (
      SELECT
        @control_id AS control_id,
        @is_halted AS is_halted,
        @halt_reason AS halt_reason,
        @halted_by AS halted_by
    ) AS source
    ON target.control_id = source.control_id
    WHEN MATCHED THEN
      UPDATE SET
        is_halted = source.is_halted,
        halt_reason = source.halt_reason,
        halted_by = source.halted_by,
        halted_at = SYSDATETIMEOFFSET(),
        updated_at = SYSDATETIMEOFFSET()
    WHEN NOT MATCHED THEN
      INSERT (control_id, is_halted, halt_reason, halted_by, halted_at, updated_at)
      VALUES (
        source.control_id,
        source.is_halted,
        source.halt_reason,
        source.halted_by,
        SYSDATETIMEOFFSET(),
        SYSDATETIMEOFFSET()
      )
    OUTPUT
      inserted.is_halted,
      inserted.halt_reason,
      inserted.halted_by,
      inserted.halted_at,
      inserted.updated_at;
  `);

  return rowToState(result.recordset[0] as PipelineControlRow);
}

export async function releasePipelineKillSwitch(params: {
  releasedBy: string;
}): Promise<PipelineControlState> {
  await requirePipelineControlTable();

  const pool = await getPool();
  const request = pool.request();
  request.input("control_id", sql.Int, CONTROL_ROW_ID);
  request.input("halted_by", sql.NVarChar(200), params.releasedBy);

  const result = await request.query(`
    MERGE pipeline_control AS target
    USING (
      SELECT
        @control_id AS control_id,
        @halted_by AS halted_by
    ) AS source
    ON target.control_id = source.control_id
    WHEN MATCHED THEN
      UPDATE SET
        is_halted = 0,
        halt_reason = NULL,
        halted_by = source.halted_by,
        halted_at = NULL,
        updated_at = SYSDATETIMEOFFSET()
    WHEN NOT MATCHED THEN
      INSERT (control_id, is_halted, halt_reason, halted_by, halted_at, updated_at)
      VALUES (
        source.control_id,
        0,
        NULL,
        source.halted_by,
        NULL,
        SYSDATETIMEOFFSET()
      )
    OUTPUT
      inserted.is_halted,
      inserted.halt_reason,
      inserted.halted_by,
      inserted.halted_at,
      inserted.updated_at;
  `);

  return rowToState(result.recordset[0] as PipelineControlRow);
}

export async function assertPipelineMutationsAllowed(action: string): Promise<void> {
  const state = await getPipelineControlState();
  if (!state.table_present) {
    throw new Error(
      "pipeline_control table is missing. Apply SQL migration 039_pipeline_kill_switch.sql first."
    );
  }

  if (!state.is_halted) {
    return;
  }

  const haltedAt = state.halted_at ? ` since ${state.halted_at}` : "";
  const reason = state.halt_reason ? ` Reason: ${state.halt_reason}` : "";
  throw new Error(
    `Pipeline kill switch is active${haltedAt}. ${action} is blocked until the kill switch is released.${reason}`
  );
}
