# Embedding Worker

The embedding worker is a queue-driven Python service that generates vector embeddings for document chunks using the Azure OpenAI Embeddings API. It sits in the fourth position of the five-step document processing pipeline (extraction, field_extraction, chunking, **embedding**, indexing), consuming the output of the chunking step and producing dense vectors that the indexing step later writes to Elasticsearch.

The worker is designed for single-instance, high-concurrency operation. A thread pool processes many documents in parallel while an adaptive rate limiter paces API calls against Azure OpenAI token and request quotas. KEDA scales the container to zero when the queue is empty and to one when work arrives.

## Architecture

```
Azure Storage Queue            Thread Pool              Azure OpenAI
("embedding-tasks")           (20 threads)             Embeddings API
       |                          |                         |
       |  poll for messages       |                         |
       |------------------------->|                         |
       |                          |  load chunks from SQL   |
       |                          |------------------------>|  (SQL Server)
       |                          |                         |
       |                          |  POST /embeddings       |
       |                          |------------------------>|
       |                          |  <-- vectors            |
       |                          |                         |
       |                          |  save vectors to SQL    |
       |                          |------------------------>|  (SQL Server)
       |  delete message          |                         |
       |<-------------------------|                         |
```

### Processing flow for a single document

1. A queue message containing `{"row_key": "...", "step_id": "embedding"}` arrives on the `embedding-tasks` Azure Storage Queue.
2. The worker marks the step as started in `document_step_state`.
3. Step configuration is loaded from `document_step_state.config` (optional overrides such as `chunk_types`).
4. Chunk data is read from `chunking_runs` and `chunking_outputs` in SQL Server.
5. Chunks are filtered by type (default: `CLAUSE` and `BODY` only). Oversized chunks are truncated at a word boundary to stay within the model's token limit.
6. Eligible chunks are batched (up to 128 per batch) and sent to the Azure OpenAI Embeddings API with tenacity retry logic for transient errors.
7. Results are written to `embedding_runs` (run metadata) and `embedding_outputs` (one row per vector, stored as `VARBINARY(MAX)`) in a single SQL transaction. The step is marked as done in `document_step_state`.
8. On success the queue message is deleted. On transient error the message becomes visible again for automatic retry. On permanent error the error is recorded in SQL and the message is deleted.

### Concurrency and rate limiting

The worker runs a `ThreadPoolExecutor` with a configurable number of workers (default 20). An `AdaptiveRateLimiter` reads `x-ratelimit-remaining-tokens` and `x-ratelimit-remaining-requests` headers from every API response and blocks `acquire()` calls when the budget is exhausted. On 429 responses, all threads pause until the `Retry-After` window elapses. This approach saturates the API without crashing on rate-limit spikes and requires no shared state between instances.

## Key Files

| File | Purpose |
|---|---|
| `main.py` | Entry point. Configures logging, signal handlers, thread pool, and the queue-polling loop. Delegates to the shared `run_worker_loop` for rolling message scheduling with in-flight caps and visibility renewal. |
| `embedder.py` | Azure OpenAI integration. Creates the client via managed identity, filters chunks by type, truncates oversized text, batches texts, and calls the Embeddings API with tenacity retry. Returns an output dict with model info, counts, and a mapping of chunk index to vector. |
| `sql_client.py` | SQL Server data access. `load_chunks` reads from `chunking_runs`/`chunking_outputs`. `save_embeddings` writes to `embedding_runs`/`embedding_outputs` and marks the step done, all in one transaction. `set_embedding_error` records failures. |
| `queue_client.py` | Thin wrapper around the Azure Storage Queue SDK. Handles receive, delete, send, and visibility-timeout renewal for long-running tasks. |
| `requirements.txt` | Python dependencies (pinned lower bounds). |
| `Dockerfile` | Multi-stage build: installs ODBC Driver 18, copies shared modules from the `shared` build context, installs pip dependencies, and runs `python -m embedding_worker.main`. |

### Shared modules (copied into the image at build time)

| Module | Purpose |
|---|---|
| `pipeline_common.py` | ODBC connection string conversion, queue message parsing, step config loading, step started marker. |
| `pipeline_worker.py` | `tracked_processing()` context manager (Sentry transactions + duration metrics) and `WorkerMetrics` class (success/error counters, resource collection). |
| `queue_worker.py` | Generic rolling queue-consumer loop with in-flight caps and lease renewal. Used by all pipeline workers. |
| `rate_limiter.py` | `AdaptiveRateLimiter` that paces API calls using response headers. Thread-safe. |
| `health_probe.py` | TCP listener on a configurable port for Container Apps startup probes. |
| `sentry_config.py` | Shared Sentry SDK initialization with OpenAI integration. |
| `resource_metrics.py` | Background daemon thread collecting CPU/memory/disk metrics via stdlib. |

## Environment Variables

### Required

| Variable | Description |
|---|---|
| `SQL_CONNECTION_STRING` | ADO.NET-style connection string for SQL Server. Injected as a Key Vault secret. |
| `QUEUE_STORAGE_ACCOUNT_NAME` | Azure Storage account hosting the queue (e.g. `REDACTED`). |
| `LLM_BASE_URL` | Azure OpenAI endpoint URL (e.g. `https://<service>.openai.azure.com/`). |

### Optional (with defaults)

| Variable | Default | Description |
|---|---|---|
| `QUEUE_NAME` | `embedding-tasks` | Azure Storage Queue name to poll. |
| `EMBEDDING_MODEL` | `text-embedding-3-small` | Azure OpenAI deployment/model name. |
| `EMBED_BATCH_SIZE` | `128` | Maximum texts per embedding API call. |
| `MAX_EMBED_TOKENS` | `7000` | Token limit guard. Texts exceeding `MAX_EMBED_TOKENS * 4` characters are truncated. |
| `CONCURRENT_WORKERS` | `16` (Terraform sets `20`) | Thread pool size. |
| `MAX_IN_FLIGHT` | Same as `CONCURRENT_WORKERS` | Maximum queue messages being processed concurrently. |
| `VISIBILITY_TIMEOUT` | `600` | Seconds before an unprocessed queue message becomes visible again. |
| `VISIBILITY_RENEW_INTERVAL` | 50% of `VISIBILITY_TIMEOUT` | Seconds between visibility renewal attempts for in-flight messages. |
| `POLL_INTERVAL` | `0.5` | Seconds between queue polls when idle. |
| `RATE_LIMIT_ENABLED` | `true` | Set to `false` to disable the adaptive rate limiter. |
| `HEALTH_PORT` | `8081` | TCP port for startup probe. |
| `SENTRY_DSN` | (empty) | Sentry DSN. When empty, Sentry is disabled. |
| `SENTRY_ENVIRONMENT` | `dev` | Sentry environment tag. |
| `SENTRY_TRACES_SAMPLE_RATE` | `1.0` | Sentry transaction sampling rate. |

## Database Tables

### Read

- **`chunking_runs`** -- Per-document chunking run metadata (`chunk_count`, `chunking_mode`, `template`).
- **`chunking_outputs`** -- Individual chunk rows (`content`, `chunk_type`, `hierarchy_path`, etc.).
- **`document_step_state`** -- Step configuration and state. Read for `config` column, written for `is_done`, `error`, `started_at`, `completed_at`.

### Written

- **`embedding_runs`** -- One row per document: `model`, `dims`, `total_chunks`, `embedded_chunks`, `embed_chunk_types`, `completed_at`.
- **`embedding_outputs`** -- One row per embedded chunk: `row_key`, `chunk_index`, `vector` (binary-packed float array in `VARBINARY(MAX)`).
- **`document_step_state`** -- Updated to mark the step as done or to record errors.

## Deployment

The embedding worker runs as an **Azure Container App** in the `dev` environment.

- **Container resources**: 1 vCPU, 2 GiB memory.
- **Scaling**: KEDA scales between 0 and 1 replicas based on the `embedding-tasks` queue length (threshold: 3 messages). The worker is not designed for multi-instance scaling; concurrency is achieved through the thread pool.
- **Startup probe**: TCP check on port 8081. The probe port only opens after successful initialization.
- **Authentication**: Azure Managed Identity (system-assigned). The identity has `Cognitive Services OpenAI User` on the AI Services resource, `Storage Queue Data Contributor` on the pipeline storage account, and `Key Vault Secrets User` on the app Key Vault.
- **Secrets**: `SQL_CONNECTION_STRING` is sourced from Azure Key Vault via the Container App's secret reference mechanism.

### CI/CD

The GitHub Actions workflow at `.github/workflows/deploy-embedding-worker.yml` triggers on pushes to `main` that touch `applications/embedding_worker/**` or any of the shared modules. It calls the reusable `build-deploy-app.yml` workflow, which builds the Docker image on the runner, pushes it to the Azure Container Registry (`REDACTED`), and updates the Container App.

### Building locally

```bash
cd applications
docker build \
  -f embedding_worker/Dockerfile \
  --build-context shared=shared \
  -t embedding-worker:local \
  embedding_worker
```

The `--build-context shared=shared` flag is required because the Dockerfile copies shared modules from a named build context.

## Dependencies

From `requirements.txt`:

- `azure-storage-queue>=12.9.0` -- Azure Storage Queue SDK
- `azure-identity>=1.15.0` -- Azure managed identity and `DefaultAzureCredential`
- `pyodbc>=5.1.0` -- ODBC database driver for SQL Server
- `openai>=1.40.0` -- Azure OpenAI client (used via `AzureOpenAI`)
- `tenacity>=8.2.0` -- Retry logic with exponential backoff
- `sentry-sdk>=2.44.0` -- Error tracking, performance monitoring, and metrics

The Docker image also installs ODBC Driver 18 for SQL Server at the system level.

## Step Configuration

The worker reads optional per-document configuration from the `config` column in `document_step_state`. Supported fields:

| Field | Type | Default | Description |
|---|---|---|---|
| `chunk_types` | `list[str]` | `["CLAUSE", "BODY"]` | Which chunk types to embed. Other types (e.g. `HEADER`, `FOOTER`) are skipped. |
| `model` | `string` | (logged only) | Recorded in Sentry spans for diagnostics; does not override the API model. |

## Error Handling

- **Transient errors** (`RateLimitError`, `APITimeoutError`, `APIConnectionError`, `InternalServerError`, `ConnectionError`, `TimeoutError`): The queue message is left visible for automatic retry. Within a single processing attempt, tenacity retries with random exponential backoff for up to 5 minutes before giving up.
- **Permanent errors** (all other exceptions): The error is recorded in `document_step_state.error`, captured in Sentry, and the queue message is deleted.
- **Empty or missing chunks**: Recorded as an error in `document_step_state` without retrying.
- **Oversized text**: Truncated at a word boundary to `MAX_EMBED_TOKENS * 4` characters (~7000 tokens with a 14.5% safety margin). A warning is logged and the truncation count is tracked in metrics.

## Observability

- **Sentry transactions**: Each document creates a `pipeline.process` transaction with spans for config loading, chunk loading, embedding generation, and result saving.
- **Sentry metrics**: `embedding.duration`, `embedding.documents_processed`, `embedding.errors` (tagged `transient`/`permanent`), `embedding.input_chunks`, `embedding.chunks_embedded`, `embedding.chunks_skipped`, `embedding.chunks_truncated`.
- **Rate limiter metrics**: `rate_limiter.acquire_wait`, `rate_limiter.tokens_consumed`, `rate_limiter.remaining_tokens`, `rate_limiter.utilization`, `rate_limiter.throttled`.
- **Resource metrics**: CPU, memory, and disk usage collected by a background daemon thread.
- **Structured logging**: All log lines include timestamp, level, logger name, and contextual fields (`row_key`, chunk counts, durations).
