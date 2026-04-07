# Pipeline Bridge Function App

Azure Function that bridges the SQL-based document processing pipeline to per-step Azure Storage Queues. It reads work items from a staging table (`pipeline_queue`) in SQL and dispatches them as messages to the appropriate worker queue for each pipeline step.

## Architecture

The pipeline bridge implements a **queue-triggered wakeup signal pattern** with three participants:

```
SQL Trigger / Stored Procs                Pipeline Bridge (this function)          Pipeline Workers
-----------------------------             ---------------------------------        ----------------
trg_step_state_enqueue                    BridgeSignalProcessor (Queue)            extraction-worker
sp_sync_all_rules                           |                                      chunking-worker
sp_rerun_steps                              |-- drain pipeline_queue               embedding-worker
      |                                     |   (batches of 500, row-level locks)  indexing-worker
      |-- INSERT INTO pipeline_queue        |-- send to per-step Storage Queues    field-extraction-worker
      |-- POST wakeup to bridge-signal      |                                      anonymisation-worker
           Storage Queue (direct,         DailyReconciliation (Timer 04:30 Berlin)
           via sp_invoke_external_          |-- find missed items
           rest_endpoint)                   |-- INSERT INTO pipeline_queue
                                            |-- send wakeup to bridge-signal
```

### Flow

1. **SQL trigger fires** on `document_step_state` changes. The trigger evaluates DAG dependencies, inserts ready work items into `pipeline_queue`, and writes a wakeup message directly to the `bridge-signal` Storage Queue (via `sp_invoke_external_rest_endpoint`, no HTTP proxy).

2. **BridgeSignalProcessor** wakes up on the queue message. It drains `pipeline_queue` in batches of 500 using `UPDLOCK + READPAST + ROWLOCK` for row-level locking, sends base64-encoded JSON messages to per-step worker queues, and marks rows as processed. It loops until the table is empty.

3. **DailyReconciliation** runs at 04:30 Europe/Berlin as a safety net. It finds any `document_step_state` rows that should be queued but were missed (no `queued_at`, dependencies satisfied, not already in queue). It inserts them into `pipeline_queue` and sends a wakeup to `bridge-signal`. It also cleans up processed `pipeline_queue` entries older than 7 days.

### Concurrency

Multiple function instances may run simultaneously if multiple wakeup messages exist. The `UPDLOCK + READPAST + ROWLOCK` SQL hints guarantee each instance processes non-overlapping rows with zero contention. If all remaining rows are locked by another instance, the SELECT returns 0 rows and the instance exits cleanly.

### Crash Recovery

Each batch is committed independently. If the function crashes mid-drain:
- Completed batches are durable (rows marked `processed_at`).
- The in-flight batch is lost. Those rows stay unprocessed.
- The wakeup message resurfaces after `visibilityTimeout` (10 minutes) and a new instance retries the remaining rows.

Workers handle duplicate messages idempotently via `is_done` checks.

## Key Files

| File | Purpose |
|------|---------|
| `pipeline_bridge/function_app.py` | All function logic: queue trigger, timer trigger, drain loop, helpers |
| `pipeline_bridge/host.json` | Azure Functions host configuration (queue settings, extension bundle) |
| `pipeline_bridge/requirements.txt` | Python dependencies |
| `pipeline_bridge/.funcignore` | Files excluded from deployment package |
| `pipeline_bridge/tests/conftest.py` | Test fixtures with in-memory SQL simulation (UPDLOCK/READPAST semantics) |
| `pipeline_bridge/tests/test_bridge_dry_run.py` | Comprehensive dry-run tests (batch sizes, concurrency, failures, crash recovery) |

## Functions

### BridgeSignalProcessor (Queue Trigger)

- **Trigger**: `bridge-signal` Storage Queue on the function's own storage account
- **Behavior**: Drains `pipeline_queue` in batches of 500 until empty, sends messages to per-step worker queues
- **Execution time**: Unbounded on FC1 (runs until work is done)
- **Retry**: If it crashes, the queue message resurfaces after 10 minutes (`visibilityTimeout`)
- **Max dequeue**: 5 attempts before the message is moved to the poison queue

### DailyReconciliation (Timer Trigger)

- **Schedule**: `0 30 4 * * *` (04:30 Europe/Berlin daily, configured via `WEBSITE_TIME_ZONE`)
- **Behavior**: Finds missed items in `document_step_state`, inserts them into `pipeline_queue`, sends a wakeup to `bridge-signal`, and purges processed queue entries older than 7 days
- **Does not process inline**: Only enqueues and wakes up the queue trigger

## Environment Variables

| Variable | Source | Description |
|----------|--------|-------------|
| `SqlConnectionString` | Key Vault (via Terraform) | ADO.NET connection string to Azure SQL. Converted to ODBC format at runtime. |
| `QueueStorageConnection` | Terraform (auto-generated) | Connection string to the function's own storage account (hosts `bridge-signal` queue). |
| `QUEUE_ACCOUNT_NAME` | Terraform | Storage account name for pipeline worker queues (e.g. `REDACTED`). Worker queue names are discovered dynamically from the `pipeline_steps` SQL table. |
| `BRIDGE_SIGNAL_QUEUE` | Terraform | Name of the wakeup signal queue (default: `bridge-signal`). |
| `WEBSITE_TIME_ZONE` | Terraform | Timezone for timer triggers (`Europe/Berlin`). |
| `SENTRY_DSN` | Terraform | Sentry DSN for error tracking. Optional. |
| `SENTRY_ENVIRONMENT` | Terraform | Sentry environment tag (e.g. `dev`). |
| `SENTRY_RELEASE` | Not set | Sentry release identifier. Defaults to `unknown`. |
| `SENTRY_TRACES_SAMPLE_RATE` | Not set | Sentry trace sampling rate. Defaults to `0` (no tracing). |
| `APPLICATIONINSIGHTS_CONNECTION_STRING` | Terraform | Application Insights connection string. Optional. |

## Queue Configuration (host.json)

```json
{
  "extensions": {
    "queues": {
      "maxPollingInterval": "00:00:30",
      "batchSize": 1,
      "maxDequeueCount": 5,
      "visibilityTimeout": "00:10:00",
      "messageEncoding": "none"
    }
  }
}
```

- **batchSize 1**: Only one wakeup message processed at a time per instance. The function itself handles batching internally via the drain loop.
- **visibilityTimeout 10 min**: If the function crashes, the message reappears after 10 minutes for retry.
- **maxDequeueCount 5**: After 5 failed attempts, the message goes to the poison queue.
- **messageEncoding none**: The SQL trigger sends raw XML payloads (not base64).

## Message Format

Messages sent to worker queues are base64-encoded JSON:

```json
{"row_key": "some-document-key", "step_id": "extraction"}
```

Messages have a TTL of 48 hours (`time_to_live=172800` seconds).

Queue names are not hardcoded. They are discovered at runtime from the `pipeline_steps` SQL table (`SELECT step_id, queue_name FROM pipeline_steps WHERE is_active = 1`).

## Infrastructure

Defined in `infrastructure/modules/function-app/pipeline-bridge/`.

| Resource | Name | Purpose |
|----------|------|---------|
| Function App | `REDACTED` | Flex Consumption (FC1), Python 3.11, Linux |
| App Service Plan | `REDACTED` | FC1 SKU |
| Storage Account | `REDACTED` | Function runtime, deployment artifacts, `bridge-signal` queue |
| Storage Queue | `bridge-signal` | Wakeup signal queue |

**Compute**: Flex Consumption (FC1) with up to 40 instances and 2048 MB memory per instance.

**Networking**: VNet-integrated via the `functions` subnet. All outbound traffic routes through the VNet.

**Identity**: System-assigned managed identity with:
- Key Vault Secrets User (for `SqlConnectionString`)
- Storage Queue Data Contributor on pipeline storage (to send messages to worker queues)
- Storage Blob Data Contributor on client storage

**ODBC connection pooling** is explicitly disabled (`pyodbc.pooling = False`) to allow the serverless SQL database to auto-pause when idle.

## Deployment

Deployed via GitHub Actions using the `Azure/functions-action` with remote build.

**Trigger**: Push to `main` that changes files under `applications/functions/pipeline_bridge/`, or manual `workflow_dispatch`.

**Workflow**: `.github/workflows/deploy-pipeline-bridge.yml` calls the reusable `.github/workflows/deploy-function-app.yml`.

The deployment uses Azure remote build (`remote-build: true`), which installs Python dependencies on the Azure side. No local `pip install` step.

## Dependencies

From `requirements.txt`:

| Package | Purpose |
|---------|---------|
| `azure-functions` | Azure Functions SDK (triggers, bindings) |
| `azure-identity` | `DefaultAzureCredential` for accessing pipeline Storage Queues |
| `azure-storage-blob` | Required by Azure Functions runtime |
| `azure-storage-queue` | `QueueClient` for sending messages to worker queues |
| `pyodbc` | SQL Server connectivity (ODBC Driver 18) |
| `sentry-sdk` | Error tracking and metrics |

## Observability

- **Sentry**: Error capture, transaction filtering (health checks dropped), and `pipeline.messages_enqueued` / `pipeline.reconciled` / `pipeline.queue_cleaned` counter metrics.
- **Application Insights**: Optional, configured via Terraform. Request sampling enabled, `Request` type excluded from sampling.
- **Logging**: Python `logging` module. Each batch logs progress; drain completion logs total rows processed and per-step counts.

## Tests

Tests are fully self-contained with no Azure or SQL Server dependency. The test harness in `conftest.py` provides:

- **SimulatedSQL**: In-memory implementation of `pipeline_queue` and `pipeline_steps` tables with realistic UPDLOCK/READPAST/ROWLOCK semantics.
- **Stub modules**: Lightweight stubs for `azure.functions`, `azure.storage.queue`, and `sentry_sdk` when those packages are not installed locally.
- **Mock queue clients**: Track sent messages and support configurable send failures (per-queue or per-row-key).

Run tests:

```bash
cd applications/functions/pipeline_bridge
pip install pyodbc azure-identity pytest
pytest tests/ -v
```

Test coverage includes:
- Batch size variations (0, 1, 499, 500, 501, 1500 rows)
- Multi-step routing
- Concurrent instance safety (2, 3, 4 threads)
- Orphaned/inactive step handling
- Partial queue send failures and retry
- Crash recovery (mid-batch crash, committed batches survive)
- Daily reconciliation (wakeup dispatch, no inline processing)
- Message format validation
- Idempotency on repeated calls
