import { createHash } from "node:crypto";
import { DefaultAzureCredential } from "@azure/identity";
import { QueueServiceClient } from "@azure/storage-queue";
import { getPool, sql } from "./db";
import {
  activatePipelineKillSwitch,
  getPipelineControlState,
  releasePipelineKillSwitch,
  requirePipelineControlTable,
  type PipelineControlState,
} from "./pipeline-control";

const ARM_SCOPE = "https://management.azure.com/.default";
const CONTAINER_APP_API_VERSION = "2025-07-01";
const CONTAINER_APP_STOP_TIMEOUT_MS = 120_000;
const CONTAINER_APP_POLL_INTERVAL_MS = 2_000;
const WORKER_APP_RESOURCE_IDS_ENV = "PIPELINE_WORKER_RESOURCE_IDS_JSON";
const PIPELINE_QUEUE_ACCOUNT_ENV = "PIPELINE_QUEUE_STORAGE_ACCOUNT_NAME";
const PIPELINE_QUEUE_CONNECTION_STRING_ENV = "PIPELINE_QUEUE_STORAGE_CONNECTION_STRING";
const BRIDGE_SIGNAL_ACCOUNT_ENV = "BRIDGE_SIGNAL_STORAGE_ACCOUNT_NAME";
const BRIDGE_SIGNAL_CONNECTION_STRING_ENV = "BRIDGE_SIGNAL_STORAGE_CONNECTION_STRING";
const BRIDGE_SIGNAL_QUEUE_ENV = "BRIDGE_SIGNAL_QUEUE_NAME";
const DEFAULT_BRIDGE_SIGNAL_QUEUE = "bridge-signal";
const KILL_SWITCH_ERROR_PREFIX = "Cancelled by kill switch";

const credential = new DefaultAzureCredential();
const queueClientCache = new Map<string, QueueServiceClient>();

export interface KillSwitchAppStatus {
  name: string;
  resource_id: string;
  running_status: string | null;
  stopped: boolean;
}

export interface KillSwitchQueueStatus {
  queue_name: string;
  account_name: string;
  exists: boolean;
  approximate_messages: number | null;
}

export interface KillSwitchSqlStatus {
  unfinished_rows: number;
  started_rows: number;
  queued_rows: number;
  pipeline_queue_rows: number;
}

export interface KillSwitchPreview {
  control: PipelineControlState;
  sql: KillSwitchSqlStatus;
  worker_apps: KillSwitchAppStatus[];
  worker_queues: KillSwitchQueueStatus[];
  bridge_signal_queue: KillSwitchQueueStatus | null;
  confirmation_phrase: string;
}

export interface KillSwitchExecuteResult {
  control: PipelineControlState;
  stopped_apps: Array<KillSwitchAppStatus & { stop_result: "stopped" | "already_stopped" }>;
  sql_cleanup: {
    cancelled_rows: number;
    cleared_pipeline_queue_rows: number;
  };
  cleared_queues: KillSwitchQueueStatus[];
  bridge_signal_queue: KillSwitchQueueStatus | null;
  preview: KillSwitchPreview;
}

export class KillSwitchConfirmationError extends Error {
  preview: KillSwitchPreview;

  constructor(preview: KillSwitchPreview) {
    super(
      `Kill switch confirmation mismatch. Re-run preview and use confirmation phrase "${preview.confirmation_phrase}".`
    );
    this.name = "KillSwitchConfirmationError";
    this.preview = preview;
  }
}

function parseWorkerResourceIds(): string[] {
  const raw = process.env[WORKER_APP_RESOURCE_IDS_ENV];
  if (!raw) {
    throw new Error(
      `Missing ${WORKER_APP_RESOURCE_IDS_ENV}. Configure the worker container app resource IDs in the index manager environment.`
    );
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch (error) {
    throw new Error(
      `${WORKER_APP_RESOURCE_IDS_ENV} must be valid JSON. ${error instanceof Error ? error.message : String(error)}`
    );
  }

  if (!Array.isArray(parsed) || parsed.some((value) => typeof value !== "string" || !value.trim())) {
    throw new Error(`${WORKER_APP_RESOURCE_IDS_ENV} must be a JSON array of non-empty resource ID strings.`);
  }

  if (parsed.length === 0) {
    throw new Error(
      `${WORKER_APP_RESOURCE_IDS_ENV} is empty. Configure at least one worker container app resource ID.`
    );
  }

  return parsed.map((value) => String(value));
}

function getQueueServiceClient(accountName: string): QueueServiceClient {
  const trimmed = accountName.trim();
  if (!trimmed) {
    throw new Error("Queue storage account name is empty.");
  }

  if (!queueClientCache.has(trimmed)) {
    const configuredConnectionString = getQueueConnectionString(trimmed);
    queueClientCache.set(
      trimmed,
      configuredConnectionString
        ? QueueServiceClient.fromConnectionString(configuredConnectionString)
        : new QueueServiceClient(`https://${trimmed}.queue.core.windows.net`, credential)
    );
  }

  return queueClientCache.get(trimmed)!;
}

function getQueueConnectionString(accountName: string): string | null {
  const trimmed = accountName.trim();
  if (!trimmed) {
    return null;
  }

  const pipelineAccountName = process.env[PIPELINE_QUEUE_ACCOUNT_ENV]?.trim();
  if (pipelineAccountName === trimmed) {
    return process.env[PIPELINE_QUEUE_CONNECTION_STRING_ENV]?.trim() || null;
  }

  const bridgeSignalAccountName = process.env[BRIDGE_SIGNAL_ACCOUNT_ENV]?.trim();
  if (bridgeSignalAccountName === trimmed) {
    return process.env[BRIDGE_SIGNAL_CONNECTION_STRING_ENV]?.trim() || null;
  }

  return null;
}

function getResourceName(resourceId: string): string {
  const segments = resourceId.split("/").filter(Boolean);
  return segments[segments.length - 1] ?? resourceId;
}

async function getArmToken(): Promise<string> {
  const token = await credential.getToken(ARM_SCOPE);
  if (!token?.token) {
    throw new Error("Failed to acquire Azure management token.");
  }
  return token.token;
}

async function fetchContainerApp(resourceId: string): Promise<KillSwitchAppStatus> {
  const token = await getArmToken();
  const response = await fetch(
    `https://management.azure.com${resourceId}?api-version=${CONTAINER_APP_API_VERSION}`,
    {
      method: "GET",
      headers: {
        Authorization: `Bearer ${token}`,
        Accept: "application/json",
      },
    }
  );

  if (!response.ok) {
    const body = (await response.text()).trim();
    throw new Error(
      `Failed to fetch worker app ${getResourceName(resourceId)} (HTTP ${response.status})${body ? `: ${body}` : ""}`
    );
  }

  const data = await response.json() as {
    properties?: {
      runningStatus?: unknown;
    };
  };

  const runningStatus =
    typeof data.properties?.runningStatus === "string"
      ? data.properties.runningStatus
      : null;

  return {
    name: getResourceName(resourceId),
    resource_id: resourceId,
    running_status: runningStatus,
    stopped: runningStatus?.toLowerCase() === "stopped",
  };
}

async function stopContainerApp(resourceId: string): Promise<KillSwitchAppStatus & { stop_result: "stopped" | "already_stopped" }> {
  const current = await fetchContainerApp(resourceId);
  if (current.stopped) {
    return { ...current, stop_result: "already_stopped" };
  }

  const token = await getArmToken();
  const response = await fetch(
    `https://management.azure.com${resourceId}/stop?api-version=${CONTAINER_APP_API_VERSION}`,
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`,
        Accept: "application/json",
      },
    }
  );

  if (![200, 202, 204, 409].includes(response.status)) {
    const body = (await response.text()).trim();
    throw new Error(
      `Failed to stop worker app ${current.name} (HTTP ${response.status})${body ? `: ${body}` : ""}`
    );
  }

  const deadline = Date.now() + CONTAINER_APP_STOP_TIMEOUT_MS;
  while (Date.now() < deadline) {
    const status = await fetchContainerApp(resourceId);
    if (status.stopped) {
      return { ...status, stop_result: "stopped" };
    }

    await new Promise((resolve) => setTimeout(resolve, CONTAINER_APP_POLL_INTERVAL_MS));
  }

  throw new Error(
    `Timed out waiting for worker app ${current.name} to stop after ${CONTAINER_APP_STOP_TIMEOUT_MS / 1000}s.`
  );
}

async function getQueueStatus(accountName: string, queueName: string): Promise<KillSwitchQueueStatus> {
  const queue = getQueueServiceClient(accountName).getQueueClient(queueName);
  const exists = await queue.exists();
  if (!exists) {
    return {
      queue_name: queueName,
      account_name: accountName,
      exists: false,
      approximate_messages: null,
    };
  }

  const properties = await queue.getProperties();
  return {
    queue_name: queueName,
    account_name: accountName,
    exists: true,
    approximate_messages: properties.approximateMessagesCount ?? null,
  };
}

async function clearQueue(accountName: string, queueName: string): Promise<KillSwitchQueueStatus> {
  const queue = getQueueServiceClient(accountName).getQueueClient(queueName);
  const exists = await queue.exists();
  if (!exists) {
    return {
      queue_name: queueName,
      account_name: accountName,
      exists: false,
      approximate_messages: null,
    };
  }

  const before = await queue.getProperties();
  await queue.clearMessages();

  return {
    queue_name: queueName,
    account_name: accountName,
    exists: true,
    approximate_messages: before.approximateMessagesCount ?? null,
  };
}

async function getKillSwitchSqlStatus(): Promise<KillSwitchSqlStatus> {
  const pool = await getPool();
  const result = await pool.request().query(`
    SELECT
      SUM(CASE WHEN should_run = 1 AND is_done = 0 AND error IS NULL AND stopped = 0 THEN 1 ELSE 0 END) AS unfinished_rows,
      SUM(CASE WHEN should_run = 1 AND is_done = 0 AND error IS NULL AND stopped = 0 AND started_at IS NOT NULL THEN 1 ELSE 0 END) AS started_rows,
      SUM(CASE WHEN should_run = 1 AND is_done = 0 AND error IS NULL AND stopped = 0 AND queued_at IS NOT NULL THEN 1 ELSE 0 END) AS queued_rows,
      (
        SELECT COUNT(*)
        FROM pipeline_queue
        WHERE processed_at IS NULL
      ) AS pipeline_queue_rows
    FROM document_step_state
  `);

  const row = result.recordset[0] as
    | {
      unfinished_rows?: number;
      started_rows?: number;
      queued_rows?: number;
      pipeline_queue_rows?: number;
    }
    | undefined;

  return {
    unfinished_rows: row?.unfinished_rows ?? 0,
    started_rows: row?.started_rows ?? 0,
    queued_rows: row?.queued_rows ?? 0,
    pipeline_queue_rows: row?.pipeline_queue_rows ?? 0,
  };
}

async function getAllPipelineQueueNames(): Promise<string[]> {
  const pool = await getPool();
  const result = await pool.request().query(`
    SELECT DISTINCT queue_name
    FROM pipeline_steps
    WHERE queue_name IS NOT NULL
      AND LTRIM(RTRIM(queue_name)) <> ''
  `);

  return result.recordset
    .map((row) => String(row.queue_name))
    .filter((value, index, all) => all.indexOf(value) === index);
}

function buildConfirmationPhrase(input: {
  control: PipelineControlState;
  sql: KillSwitchSqlStatus;
  workerApps: KillSwitchAppStatus[];
  workerQueues: KillSwitchQueueStatus[];
  bridgeSignalQueue: KillSwitchQueueStatus | null;
}): string {
  const queueTotal = input.workerQueues.reduce(
    (sum, queue) => sum + (queue.approximate_messages ?? 0),
    0
  );
  const runningAppCount = input.workerApps.filter((app) => !app.stopped).length;
  const signalCount = input.bridgeSignalQueue?.approximate_messages ?? 0;

  const digest = createHash("sha256")
    .update(
      JSON.stringify({
        halted: input.control.is_halted,
        unfinished_rows: input.sql.unfinished_rows,
        started_rows: input.sql.started_rows,
        queued_rows: input.sql.queued_rows,
        pipeline_queue_rows: input.sql.pipeline_queue_rows,
        worker_queue_total: queueTotal,
        bridge_signal_total: signalCount,
        running_app_count: runningAppCount,
      })
    )
    .digest("hex")
    .slice(0, 10)
    .toUpperCase();

  return `KILL-${digest}`;
}

export async function previewPipelineKillSwitch(): Promise<KillSwitchPreview> {
  const [control, sqlStatus] = await Promise.all([
    getPipelineControlState(),
    getKillSwitchSqlStatus(),
  ]);

  const workerAppIds = parseWorkerResourceIds();
  const workerApps = await Promise.all(workerAppIds.map((resourceId) => fetchContainerApp(resourceId)));

  const pipelineQueueAccountName = process.env[PIPELINE_QUEUE_ACCOUNT_ENV];
  if (!pipelineQueueAccountName) {
    throw new Error(
      `Missing ${PIPELINE_QUEUE_ACCOUNT_ENV}. Configure the pipeline worker queue storage account name in the index manager environment.`
    );
  }

  const queueNames = await getAllPipelineQueueNames();
  const workerQueues = await Promise.all(
    queueNames.map((queueName) => getQueueStatus(pipelineQueueAccountName, queueName))
  );

  const bridgeSignalAccountName = process.env[BRIDGE_SIGNAL_ACCOUNT_ENV];
  const bridgeSignalQueueName =
    process.env[BRIDGE_SIGNAL_QUEUE_ENV] || DEFAULT_BRIDGE_SIGNAL_QUEUE;

  const bridgeSignalQueue = bridgeSignalAccountName
    ? await getQueueStatus(bridgeSignalAccountName, bridgeSignalQueueName)
    : null;

  const confirmation_phrase = buildConfirmationPhrase({
    control,
    sql: sqlStatus,
    workerApps,
    workerQueues,
    bridgeSignalQueue,
  });

  return {
    control,
    sql: sqlStatus,
    worker_apps: workerApps,
    worker_queues: workerQueues,
    bridge_signal_queue: bridgeSignalQueue,
    confirmation_phrase,
  };
}

async function cancelOutstandingPipelineWork(reason: string): Promise<{
  cancelled_rows: number;
  cleared_pipeline_queue_rows: number;
}> {
  const pool = await getPool();
  const transaction = pool.transaction();
  await transaction.begin();

  try {
    const request = transaction.request();
    request.input(
      "kill_error",
      sql.NVarChar(sql.MAX),
      `${KILL_SWITCH_ERROR_PREFIX}: ${reason}`.slice(0, 4000)
    );

    const result = await request.query(`
      DECLARE @cancelled_rows INT = (
        SELECT COUNT(*)
        FROM document_step_state
        WHERE should_run = 1
          AND is_done = 0
          AND error IS NULL
          AND stopped = 0
      );

      UPDATE document_step_state
      SET
        error = @kill_error,
        completed_at = SYSDATETIMEOFFSET(),
        queued_at = NULL,
        started_at = NULL
      WHERE should_run = 1
        AND is_done = 0
        AND error IS NULL
        AND stopped = 0;

      DELETE FROM pipeline_queue
      WHERE processed_at IS NULL;

      SELECT
        @cancelled_rows AS cancelled_rows,
        @@ROWCOUNT AS cleared_pipeline_queue_rows;
    `);

    await transaction.commit();

    const row = result.recordset[0] as
      | { cancelled_rows?: number; cleared_pipeline_queue_rows?: number }
      | undefined;

    return {
      cancelled_rows: row?.cancelled_rows ?? 0,
      cleared_pipeline_queue_rows: row?.cleared_pipeline_queue_rows ?? 0,
    };
  } catch (error) {
    await transaction.rollback();
    throw error;
  }
}

export async function executePipelineKillSwitch(args: {
  reason: string;
  confirmation: string;
  requestedBy: string;
}): Promise<KillSwitchExecuteResult> {
  const preview = await previewPipelineKillSwitch();
  if (args.confirmation.trim() !== preview.confirmation_phrase) {
    throw new KillSwitchConfirmationError(preview);
  }

  await requirePipelineControlTable();

  const control = await activatePipelineKillSwitch({
    reason: args.reason.trim(),
    haltedBy: args.requestedBy,
  });

  let stopResults: Array<KillSwitchAppStatus & { stop_result: "stopped" | "already_stopped" }>;
  try {
    stopResults = await Promise.all(
      parseWorkerResourceIds().map((resourceId) => stopContainerApp(resourceId))
    );
  } catch (error) {
    throw new Error(
      `Kill switch was activated, but worker shutdown did not complete. ${error instanceof Error ? error.message : String(error)}`
    );
  }

  const sqlCleanup = await cancelOutstandingPipelineWork(args.reason.trim());

  const pipelineQueueAccountName = process.env[PIPELINE_QUEUE_ACCOUNT_ENV]!;
  const queueNames = await getAllPipelineQueueNames();
  const clearedQueues = await Promise.all(
    queueNames.map((queueName) => clearQueue(pipelineQueueAccountName, queueName))
  );

  const bridgeSignalAccountName = process.env[BRIDGE_SIGNAL_ACCOUNT_ENV];
  const bridgeSignalQueueName =
    process.env[BRIDGE_SIGNAL_QUEUE_ENV] || DEFAULT_BRIDGE_SIGNAL_QUEUE;
  const bridgeSignalQueue = bridgeSignalAccountName
    ? await clearQueue(bridgeSignalAccountName, bridgeSignalQueueName)
    : null;

  return {
    control,
    stopped_apps: stopResults,
    sql_cleanup: sqlCleanup,
    cleared_queues: clearedQueues,
    bridge_signal_queue: bridgeSignalQueue,
    preview: await previewPipelineKillSwitch(),
  };
}

export async function releasePipelineKillSwitchState(args: {
  requestedBy: string;
}): Promise<PipelineControlState> {
  await requirePipelineControlTable();
  return releasePipelineKillSwitch({
    releasedBy: args.requestedBy,
  });
}
