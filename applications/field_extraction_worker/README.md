# Field Extraction Worker

The field extraction worker is a queue-driven service that uses an LLM to extract structured metadata fields from document text. It sits at the `field_extraction` step in the Open Legal RAG pipeline -- after text extraction (Tika) and before chunking, embedding, and indexing.

The worker polls an Azure Storage Queue for document identifiers, loads the previously extracted plain text from SQL Server, sends it to an OpenAI-compatible LLM with a dynamically configured prompt, and writes the resulting structured fields back to SQL. It also evaluates per-field "stop conditions" that can halt a document from progressing further through the pipeline (for example, filtering out documents in an unwanted language or category).

## Architecture

```
Azure Storage Queue              SQL Server
 (field-extraction-tasks)         (extraction_outputs, field_extraction_outputs,
        |                          document_step_state)
        |  poll                          ^    |
        v                               |    | load extracted text
   +------------------------+           |    | load step config
   | Field Extraction Worker | ----------+    |
   +------------------------+                 |
        |                                     |
        |  LLM call (chat completions)        |
        v                                     |
   OpenAI / Azure OpenAI           save fields + update step state
   (gpt-5-nano / gpt-4o-mini)
```

**Processing flow per document:**

1. Receive a queue message containing `row_key` (and optionally `step_id`).
2. Mark the step as started in `document_step_state` (sets `started_at`).
3. Load the step configuration from `document_step_state.config` -- this contains the list of fields to extract, their types, descriptions, enum options, stop values, and a `max_input_chars` limit.
4. Load the extracted plain text from `extraction_outputs`.
5. Truncate the text to `max_input_chars` (default 10,000 characters).
6. Build a system prompt describing each field, then call the LLM with JSON response format.
7. Parse the JSON response and evaluate stop conditions: if any extracted field value matches a configured `stop_values` entry, the document is marked as stopped.
8. Merge any `fixed_metadata` from the config into the extracted fields (only when the document is not stopped, and only for keys not already present).
9. Upsert results into `field_extraction_outputs` and mark `document_step_state` as done, all in a single SQL transaction.

**Concurrency model:** The worker runs as a single-instance process with an internal thread pool (default 20 concurrent workers in production). KEDA scales the Container App from 0 to 1 replica based on queue depth, but does not scale beyond 1 -- parallelism is handled within the process via `concurrent.futures.ThreadPoolExecutor`.

**Error handling:**
- Transient errors (rate limits, timeouts, connection failures) leave the message on the queue for automatic retry via visibility timeout.
- Permanent errors are recorded in `document_step_state.error`, the message is deleted, and the exception is reported to Sentry.
- LLM calls use tenacity retry with random exponential backoff (up to 120s wait, 300s total deadline) for transient API errors.

## Key Files

| File | Purpose |
|------|---------|
| `main.py` | Entry point. Configures logging, signal handlers, and the queue worker loop. Wires together the queue client, LLM client, rate limiter, and thread pool. |
| `extractor.py` | LLM integration. Creates the OpenAI/Azure OpenAI client, builds the system prompt from field definitions, calls the LLM, parses JSON output, evaluates stop conditions, and merges fixed metadata. |
| `sql_client.py` | Database operations. Loads extracted text from `extraction_outputs`, upserts results into `field_extraction_outputs`, updates `document_step_state`, and records errors. |
| `queue_client.py` | Azure Storage Queue wrapper. Handles message receive, delete, visibility renewal, and send operations using `DefaultAzureCredential`. |
| `Dockerfile` | Multi-stage build on `python:3.11-slim`. Installs ODBC Driver 18 for SQL Server, copies shared modules from the `shared` build context. |
| `requirements.txt` | Python dependencies (openai, azure-storage-queue, azure-identity, pyodbc, tenacity, sentry-sdk). |

### Shared Modules (from `applications/shared/`)

These are copied into the container at build time:

| Module | Purpose |
|--------|---------|
| `pipeline_common.py` | ODBC connection string conversion, queue message parsing, step config loading, `mark_step_started()`. |
| `pipeline_worker.py` | `tracked_processing()` context manager for Sentry transactions and duration metrics; `WorkerMetrics` for success/error counters. |
| `queue_worker.py` | Generic `run_worker_loop()` with rolling task scheduling, in-flight caps, and automatic visibility renewal. |
| `rate_limiter.py` | `AdaptiveRateLimiter` that paces API calls based on `x-ratelimit-*` response headers. |
| `health_probe.py` | TCP health probe on port 8081 for Container Apps startup probe. |
| `sentry_config.py` | Shared Sentry SDK initialization with OpenAI integration. |
| `llm_span.py` | Sentry span helper for gen_ai.request instrumentation and token usage recording. |
| `resource_metrics.py` | Background daemon thread for CPU/memory/disk metrics. |

## Environment Variables

### Required

| Variable | Description |
|----------|-------------|
| `SQL_CONNECTION_STRING` | ADO.NET-style connection string for SQL Server. Loaded from Key Vault via Container Apps secret reference. |
| `QUEUE_STORAGE_ACCOUNT_NAME` | Azure Storage account name for the task queue. |

### Optional (with defaults)

| Variable | Default | Description |
|----------|---------|-------------|
| `QUEUE_NAME` | `field-extraction-tasks` | Name of the Azure Storage Queue to poll. |
| `CONCURRENT_WORKERS` | `2` (code default), `20` (production) | Number of threads in the processing pool. |
| `VISIBILITY_TIMEOUT` | `600` | Seconds a message stays invisible after being received. |
| `POLL_INTERVAL` | `0.5` | Seconds between queue polls when idle. |
| `MAX_IN_FLIGHT` | Same as `CONCURRENT_WORKERS` | Maximum number of messages being processed simultaneously. |
| `VISIBILITY_RENEW_INTERVAL` | 50% of `VISIBILITY_TIMEOUT` (clamped 15-120s) | Seconds between visibility renewal attempts for in-flight messages. |
| `RATE_LIMIT_ENABLED` | `true` | Enable adaptive rate limiting based on API response headers. Set to `false` to disable. |
| `LLM_PROVIDER` | `openai` | LLM provider: `openai` (standard OpenAI API) or `azure` (Azure OpenAI with Entra ID auth). |
| `LLM_BASE_URL` | `https://api.openai.com/v1` | Base URL for the LLM API endpoint. For Azure OpenAI, set to the Azure AI Services endpoint. |
| `LLM_API_KEY` | (empty) | API key for the OpenAI provider. Not used when `LLM_PROVIDER=azure` (uses managed identity instead). |
| `LLM_MODEL` | `gpt-4o-mini` (code default), `gpt-5-nano` (production) | Model identifier passed to the chat completions API. |
| `HEALTH_PORT` | `8081` | TCP port for the startup health probe. |
| `SENTRY_DSN` | (empty) | Sentry DSN for error tracking and metrics. When empty, Sentry is disabled. |
| `SENTRY_ENVIRONMENT` | `dev` | Sentry environment tag. |
| `SENTRY_TRACES_SAMPLE_RATE` | `1.0` | Fraction of transactions sent to Sentry (0.0 to 1.0). |

## Deployment

The worker is deployed as an **Azure Container App** via the reusable GitHub Actions workflow.

**Container App configuration:**
- **CPU/Memory:** 1.0 vCPU / 2 GiB
- **Replicas:** 0 (idle) to 1 (active) -- KEDA scales based on queue length
- **Scale rule:** KEDA `azure-queue` trigger on `field-extraction-tasks`, threshold of 3 messages
- **Startup probe:** TCP check on port 8081
- **Identity:** System-assigned managed identity with the following RBAC roles:
  - `AcrPull` on the container registry
  - `Key Vault Secrets User` on the application Key Vault
  - `Storage Queue Data Contributor` on the pipeline storage account
  - `Cognitive Services OpenAI User` on the Azure AI Services resource (when Azure OpenAI is enabled)

**CI/CD trigger paths** (changes to any of these trigger a deploy):
- `applications/field_extraction_worker/**`
- `applications/shared/{health_probe,llm_span,pipeline_common,pipeline_worker,queue_worker,rate_limiter,resource_metrics,sentry_config}.py`

Manual deploys can be triggered via `workflow_dispatch` on the `Deploy: Field Extraction Worker` workflow.

## Dependencies

From `requirements.txt`:

| Package | Purpose |
|---------|---------|
| `azure-storage-queue>=12.9.0` | Azure Storage Queue SDK for polling and managing messages |
| `azure-identity>=1.15.0` | `DefaultAzureCredential` for managed identity auth (queue, Azure OpenAI) |
| `pyodbc>=5.1.0` | SQL Server connectivity via ODBC Driver 18 |
| `openai>=1.0.0` | OpenAI / Azure OpenAI chat completions client |
| `tenacity>=8.2.0` | Retry logic with exponential backoff for transient LLM errors |
| `sentry-sdk>=2.44.0` | Error tracking, performance monitoring, and custom metrics |

## Pipeline Context

The field extraction worker occupies the second step in the five-step document processing pipeline:

```
extraction --> field_extraction --> chunking --> embedding --> indexing
```

- **Upstream dependency (hard):** `extraction` -- the worker reads from `extraction_outputs`, which is populated by the extraction worker (Tika-based text extraction).
- **Downstream dependents:**
  - `chunking` has a **soft dependency** on `field_extraction` -- it can proceed without field extraction results but will use them if available.
  - `indexing` has a **soft dependency** on `field_extraction` -- extracted fields are merged into the search index document.

**Step configuration** is stored per-document in `document_step_state.config` as a JSON object. A typical config looks like:

```json
{
  "fields": [
    {
      "name": "language",
      "data_type": "enum",
      "description": "The primary language of the document",
      "enum_options": [
        {"value": "de", "description": "German"},
        {"value": "en", "description": "English"},
        {"value": "other", "description": "Other language"}
      ],
      "stop_values": ["other"]
    },
    {
      "name": "document_date",
      "data_type": "date",
      "description": "The date the document was issued or published"
    }
  ],
  "max_input_chars": 10000,
  "fixed_metadata": {
    "source_system": "sharepoint"
  }
}
```

**Stop conditions:** When any field's extracted value matches one of its `stop_values`, the document is marked as `stopped=1` in both `field_extraction_outputs` and `document_step_state`. Stopped documents do not progress to downstream pipeline steps. This is used to filter out irrelevant documents early (e.g., documents in unsupported languages).

**Fixed metadata:** Key-value pairs from `fixed_metadata` are merged into the extracted fields after LLM processing, but only when the document is not stopped and only for keys not already present in the LLM output. This allows pipeline rules to inject static metadata without an LLM call.

## Local Development

1. **Prerequisites:** Python 3.11+, ODBC Driver 18 for SQL Server, access to the SQL database and an OpenAI-compatible API.

2. **Install dependencies:**
   ```bash
   cd applications/field_extraction_worker
   pip install -r requirements.txt
   ```

3. **Set environment variables:**
   ```bash
   export SQL_CONNECTION_STRING="Server=...; Initial Catalog=...; User Id=...; Password=..."
   export QUEUE_STORAGE_ACCOUNT_NAME="REDACTED"
   export LLM_PROVIDER="openai"
   export LLM_API_KEY="sk-..."
   export LLM_MODEL="gpt-4o-mini"
   export CONCURRENT_WORKERS="2"
   ```

4. **Add shared modules to the Python path:**
   ```bash
   export PYTHONPATH="$(pwd):$(pwd)/../shared"
   ```

5. **Run the worker:**
   ```bash
   python -m field_extraction_worker.main
   ```

   The worker will poll the queue and process any available messages. With no messages, it idles at the configured `POLL_INTERVAL`. Press Ctrl+C for graceful shutdown.
