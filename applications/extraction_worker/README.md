# Extraction Worker

The extraction worker is the first step in the Open Legal RAG document processing pipeline. It polls an Azure Storage Queue for document identifiers, downloads the corresponding blobs from Azure Blob Storage, sends them through an Elastic Data Extraction Service (Tika) sidecar for text extraction, and writes the resulting text and metadata back to SQL Server.

The worker handles binary document formats (PDF, DOCX, PPTX, etc.) and produces plain text output stored in the `extraction_outputs` table. Once extraction completes, the worker marks the pipeline step as done in `document_step_state`, which triggers downstream steps (field extraction, chunking) via the pipeline's DAG evaluation trigger.

## Architecture

```
Azure Storage Queue          Azure Blob Storage
 (extraction-tasks)           (REDACTED)
       |                            |
       v                            v
 +---------------------+    +--------------+
 |  Extraction Worker   |--->| Download blob|
 |  (main container)    |    +--------------+
 |                      |           |
 |  ThreadPoolExecutor  |           v
 |  (4 concurrent)      |    +-------------+
 |                      |--->| Tika sidecar |  (localhost:8090)
 +---------------------+    | (Elastic DES)|
       |                     +-------------+
       v                            |
 +-------------+                    v
 | SQL Server  |<--- extracted text + metadata
 +-------------+
   - extraction_outputs       (text, metadata, version)
   - document_step_state      (is_done, error, timestamps)
   - document_system_state    (blob_exists flag)
```

### Processing flow

1. The worker receives a queue message containing `row_key` and `step_id`.
2. It marks the step as started in `document_step_state` (`started_at` timestamp).
3. It looks up the document's `blob_url` from the `document_metadata` view.
4. It downloads the blob from Azure Blob Storage using managed identity.
5. It sends the raw bytes to the Tika sidecar via HTTP PUT to `/extract_text/`.
6. It upserts the extracted text, content length, extractor version, and extraction metadata into `extraction_outputs` via a SQL MERGE.
7. It sets `is_done = 1` on `document_step_state` and commits both writes in a single transaction.
8. On success, the queue message is deleted. On permanent failure, an error is recorded and the message is also deleted.

### Concurrency model

The worker uses a `ThreadPoolExecutor` with a configurable number of threads (default 4). A shared `run_worker_loop` from the `queue_worker` module implements rolling scheduling: as soon as a thread finishes, its slot is refilled immediately. Message visibility is periodically renewed for long-running extractions to prevent re-delivery.

### Sidecar

The Tika sidecar runs as a separate container in the same Container App pod. It is the Elastic Data Extraction Service (`docker.elastic.co/integrations/data-extraction-service:0.3.6`) and listens on port 8090. The worker waits for the sidecar to become healthy before processing any messages (up to 120 seconds by default).

## Key files

| File | Purpose |
|---|---|
| `main.py` | Entry point. Configures logging, Sentry, signal handlers, and the worker loop. Defines `process_message()` with the download-extract-save pipeline and error classification. |
| `extractor.py` | Tika sidecar client. Manages a persistent `httpx.Client` connection pool and provides `extract_text()` (sends bytes, returns text + metadata) and `wait_for_tika()` (startup readiness check). |
| `queue_client.py` | Azure Storage Queue wrapper. Handles receive, delete, send, and visibility renewal operations using `DefaultAzureCredential`. |
| `sql_client.py` | SQL Server persistence layer. Thread-local connection pooling with idle timeout. Provides `lookup_document()`, `save_extraction()` (MERGE upsert + step completion in one transaction), and `set_extraction_error()`. |
| `enqueue.py` | CLI utility to manually populate the extraction queue from SQL. Supports arbitrary WHERE clauses, metadata joins, dry-run mode, and configurable limits. |
| `Dockerfile` | Multi-stage build on `python:3.11-slim`. Installs ODBC Driver 18 for SQL Server, copies shared modules from a named BuildKit context, and runs `main.py`. |
| `requirements.txt` | Python dependencies (Azure SDKs, httpx, pyodbc, sentry-sdk). |

## Shared modules (copied at build time)

These are copied from `applications/shared/` via the Dockerfile's `--from=shared` BuildKit context:

| Module | Purpose |
|---|---|
| `pipeline_common.py` | ODBC connection string builder, queue message parser, `mark_step_started()`, `set_blob_exists()`, `set_blob_missing()`. |
| `pipeline_worker.py` | `tracked_processing()` context manager for Sentry transactions and duration metrics. `WorkerMetrics` for success/error counters. |
| `queue_worker.py` | Generic `run_worker_loop()` with in-flight caps, rolling scheduling, and automatic visibility renewal. |
| `health_probe.py` | TCP health probe on a configurable port for Container App startup probes. |
| `sentry_config.py` | Shared Sentry SDK initialization with event filtering, structured logging, and container-level tagging. |
| `resource_metrics.py` | Background daemon thread that emits CPU, memory, and disk metrics to Sentry. |

## Environment variables

### Required

| Variable | Description |
|---|---|
| `SQL_CONNECTION_STRING` | ADO.NET-style connection string to SQL Server. Provided as a Key Vault secret. |
| `QUEUE_STORAGE_ACCOUNT_NAME` | Azure Storage account name for the queue (e.g. `REDACTED`). |

### Optional

| Variable | Default | Description |
|---|---|---|
| `QUEUE_NAME` | `extraction-tasks` | Azure Storage Queue name to poll. |
| `BLOB_STORAGE_ACCOUNT_NAME` | `REDACTED` | Storage account containing source document blobs. |
| `TIKA_ENDPOINT` | `http://localhost:8090` | URL of the Tika sidecar. |
| `TIKA_TIMEOUT` | `300` | HTTP timeout (seconds) for Tika extraction requests. |
| `TIKA_STARTUP_TIMEOUT` | `120` | Max seconds to wait for the Tika sidecar to become ready. |
| `CONCURRENT_WORKERS` | `4` | Number of threads in the processing pool. |
| `VISIBILITY_TIMEOUT` | `300` | Queue message visibility timeout in seconds. Set to `600` in production. |
| `POLL_INTERVAL` | `0.5` | Seconds between queue polls when idle. |
| `MAX_IN_FLIGHT` | Same as `CONCURRENT_WORKERS` | Maximum number of messages being processed simultaneously. |
| `VISIBILITY_RENEW_INTERVAL` | 50% of `VISIBILITY_TIMEOUT` (clamped 15-120s) | How often to renew message visibility for long-running tasks. |
| `EXTRACTOR_VERSION` | `data-extraction-service:0.3.6` | Version string recorded alongside extraction results. |
| `SQL_IDLE_TIMEOUT` | `120` | Seconds before idle SQL connections are closed (allows DB auto-pause). |
| `HEALTH_PORT` | `8081` | TCP port for the startup health probe. |
| `SENTRY_DSN` | (empty) | Sentry DSN for error tracking. No-op when unset. |
| `SENTRY_ENVIRONMENT` | `dev` | Sentry environment tag. |
| `SENTRY_TRACES_SAMPLE_RATE` | `1.0` | Sentry transaction sampling rate (0.0-1.0). |

## Deployment

### Infrastructure

The extraction worker runs as an Azure Container App in the `REDACTED` resource group. It is provisioned by Terraform when `enable_extraction_pipeline = true` in `infrastructure/environments/dev/main.tf`.

**Container App resources:**
- Main container: 1.0 vCPU, 2 GiB memory
- Tika sidecar: 1.5 vCPU, 3 GiB memory (JVM configured with `-Xms512m -Xmx2g -XX:+UseG1GC`)
- Scaling: 0 to N replicas (configurable via `extraction_max_replicas`), driven by a KEDA queue-length scaler on `extraction-tasks` (threshold: 3 messages)

**RBAC role assignments (managed identity):**
- `AcrPull` on the container registry
- `Key Vault Secrets User` on the application Key Vault
- `Storage Blob Data Reader` on the client storage account (`REDACTED`)
- `Storage Queue Data Contributor` on the pipeline storage account

### CI/CD

Deployments are triggered by the `deploy-extraction-worker.yml` GitHub Actions workflow on pushes to `main` that modify files in `applications/extraction_worker/` or any of the shared modules. It uses the reusable `build-deploy-app.yml` workflow which:

1. Builds the Docker image on a GitHub Actions runner (not ACR Tasks, which are blocked at the subscription level).
2. Pushes the image to `REDACTED.azurecr.io`.
3. Updates the Container App to use the new image revision, specifying `--container-name extraction-worker` (required because the app has a Tika sidecar).

Manual deploys can be triggered via `workflow_dispatch`.

### Docker build

The image is built from `python:3.11-slim` with ODBC Driver 18 for SQL Server installed from Microsoft's Debian 12 repository. Shared modules are injected via a named BuildKit context:

```
docker build \
  --build-context shared=applications/shared \
  -f applications/extraction_worker/Dockerfile \
  applications/extraction_worker
```

## Dependencies

**Python packages** (from `requirements.txt`):

| Package | Purpose |
|---|---|
| `azure-storage-queue` | Queue polling and message management |
| `azure-storage-blob` | Document blob downloads |
| `azure-identity` | `DefaultAzureCredential` for managed identity auth |
| `httpx` | HTTP client for the Tika sidecar |
| `pyodbc` | SQL Server connectivity via ODBC Driver 18 |
| `sentry-sdk` | Error tracking, performance monitoring, and metrics |

**External services:**
- Azure Storage Queue (`extraction-tasks` on the pipeline storage account)
- Azure Blob Storage (`REDACTED` -- client document storage, accessed via private endpoint)
- SQL Server (`extraction_outputs`, `document_metadata`, `document_step_state`, `document_system_state`)
- Elastic Data Extraction Service (Tika sidecar, in-pod on port 8090)
- Sentry (optional, for observability)

## Pipeline context

The extraction worker is the **first step** in the pipeline DAG:

```
extraction --> field_extraction --> chunking --> embedding --> indexing
                                      ^
                                      |
                              (soft dependency on field_extraction)
```

It is triggered when a document enters the pipeline (via rules applied by `sp_apply_rule`) and `document_step_state` for `step_id = 'extraction'` has `should_run = 1`. The pipeline bridge function or the `enqueue.py` CLI populates the Azure Storage Queue with messages.

When extraction completes (`is_done = 1`), the SQL trigger `trg_step_state_enqueue` evaluates downstream dependencies and enqueues the next eligible steps (field extraction and chunking) into their respective queues.

## Error handling

Errors are classified into two categories:

| Category | Behavior | Examples |
|---|---|---|
| **Transient** | Message stays in queue, retried after visibility timeout expires. | `ConnectionError`, `TimeoutError`, `httpx.ConnectError`, `httpx.TimeoutException`, `OSError` |
| **Permanent** | Error recorded in `document_step_state.error`, message deleted. | `ResourceNotFoundError` (blob missing), HTTP 422 (unsupported format), any other unhandled exception |

Specific permanent errors are tagged for monitoring:
- `BLOB_NOT_FOUND` -- blob no longer exists in storage; `blob_exists` set to 0 in `document_system_state`.
- `UNSUPPORTED_FORMAT` -- Tika returned HTTP 422 (file type not extractable).
- `NO_BLOB_URL` / `INVALID_BLOB_URL` -- metadata is incomplete.

## Manual enqueue tool

The `enqueue.py` script allows manual population of the extraction queue from SQL:

```bash
# Enqueue all pending extraction tasks
python enqueue.py \
  --where "should_run = 1 AND is_done = 0 AND error IS NULL AND step_id = 'extraction'" \
  --limit 1000

# Enqueue only PDFs
python enqueue.py \
  --where "dss.should_run = 1 AND dss.is_done = 0 AND dss.step_id = 'extraction' AND dm.extension = '.pdf'" \
  --join-metadata \
  --limit 500

# Dry run
python enqueue.py \
  --where "should_run = 1 AND is_done = 0 AND step_id = 'extraction'" \
  --dry-run
```

Requires `QUEUE_STORAGE_ACCOUNT_NAME` and `SQL_CONNECTION_STRING` environment variables.

## Local development

1. Ensure you have Python 3.11+, ODBC Driver 18 for SQL Server, and Docker installed.

2. Set required environment variables (or use a `.env` file -- do not commit real credentials):
   ```bash
   export SQL_CONNECTION_STRING="Server=...;Initial Catalog=...;User ID=...;Password=..."
   export QUEUE_STORAGE_ACCOUNT_NAME="REDACTED"
   export BLOB_STORAGE_ACCOUNT_NAME="REDACTED"
   ```

3. Start a local Tika sidecar:
   ```bash
   docker run -p 8090:8090 docker.elastic.co/integrations/data-extraction-service:0.3.6
   ```

4. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```

5. Copy shared modules into the working directory (or add `applications/shared` to `PYTHONPATH`):
   ```bash
   export PYTHONPATH="${PYTHONPATH}:../shared"
   ```

6. Run the worker:
   ```bash
   python main.py
   ```

Authentication to Azure services uses `DefaultAzureCredential`, which will use your `az login` session locally.
