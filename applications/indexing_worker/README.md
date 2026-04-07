# Indexing Worker

The indexing worker is the final step in the Open Legal RAG document processing pipeline. It consumes messages from an Azure Storage Queue, loads pre-computed chunks, embeddings, and metadata from SQL Server, assembles Elasticsearch documents, and bulk-indexes them into an Elasticsearch Serverless instance. When the queue is empty, KEDA scales the Container App to zero; when work arrives, it scales to one replica with up to 20 concurrent threads processing documents in parallel.

The worker also handles document and chunk-level search exclusions: it can delete previously indexed content when a document or specific chunks are marked as excluded, ensuring the search index stays consistent with review decisions made upstream.

## Architecture

```
Azure Storage Queue            SQL Server                 Elasticsearch Serverless
 (indexing-tasks)             (pipeline tables)
       |                           |                              |
       v                           v                              v
  +------------------------------------------------------------+
  |                     indexing-worker                          |
  |                                                             |
  |  main.py  (queue loop + thread pool)                        |
  |    |                                                        |
  |    +-- queue_client.py   (receive / delete / renew)         |
  |    +-- sql_client.py     (load chunks, embeddings,          |
  |    |                      metadata, field extraction,       |
  |    |                      search exclusions; save results)  |
  |    +-- indexer.py        (create ES client, ensure mapping, |
  |                           build documents, bulk index,      |
  |                           language detection, breadcrumbs)  |
  +------------------------------------------------------------+
```

### Processing flow for a single message

1. Parse the queue message to extract `row_key` and `step_id`.
2. Load `step_config` from `document_step_state` (contains the target index name, metadata field mappings, chunk type filters, and feature flags).
3. Load all indexing data in a single SQL connection: chunks (preferring anonymised variants), embeddings (binary vectors deserialized to float lists), document metadata, field extraction output, and active search exclusions.
4. If the document is fully excluded, delete any previously indexed content from Elasticsearch and record the result.
5. Detect the document language (field extraction override, then segment-based `py3langid` classification with mixed-language support).
6. Ensure the target Elasticsearch index exists and its mapping is up to date (handles concurrent index creation gracefully).
7. Build Elasticsearch documents for leaf chunks matching the configured `chunk_types`, attaching breadcrumb trails, language-specific content fields, metadata, and field extraction values.
8. Bulk-index the documents into Elasticsearch with retry logic for transient connection errors.
9. Persist indexing results to `indexing_outputs` and mark the step as done in `document_step_state` (single transaction).

### Error handling

- **Transient errors** (Elasticsearch `ConnectionError`, `ConnectionTimeout`): the message stays on the queue and will be retried after the visibility timeout expires.
- **Permanent errors**: the error is recorded on `document_step_state`, reported to Sentry, and the message is deleted from the queue.
- **Bulk indexing retries**: the `bulk_index` function uses `tenacity` with randomized exponential backoff (up to 30s wait, 120s total deadline) before surfacing the error.

## Key Files

| File | Purpose |
|------|---------|
| `main.py` | Entry point. Initializes Sentry, the ES client, the queue client, and the thread pool. Runs the shared `queue_worker.run_worker_loop` with callbacks for success, transient error, and permanent error handling. |
| `indexer.py` | Core Elasticsearch logic: client creation, index mapping management (create or update), document construction with breadcrumb hierarchy, language detection (English, German, mixed, other), bulk indexing with retries, and document deletion. |
| `sql_client.py` | All SQL Server interactions. Loads chunks (with anonymised-variant preference), embeddings (VARBINARY to float deserialization), document metadata, field extraction output, and search exclusions. Saves results and errors back to pipeline state tables. |
| `queue_client.py` | Thin wrapper around the Azure Storage Queue SDK. Handles receive, delete, send, and visibility renewal operations using `DefaultAzureCredential`. |
| `Dockerfile` | Builds from `python:3.11-slim`. Installs ODBC Driver 18 for SQL Server, pip dependencies, shared modules from `applications/shared/`, and the application package. |
| `requirements.txt` | Python dependencies: `elasticsearch`, `azure-storage-queue`, `azure-identity`, `pyodbc`, `py3langid`, `sentry-sdk`, `tenacity`. |
| `tests/test_indexer.py` | Tests for index mapping creation (including concurrent creation tolerance and dimension mismatch rejection), bulk error reporting, breadcrumb reconstruction, language-specific field routing, chunk exclusion, and language detection. |
| `tests/test_sql_client.py` | Tests for search exclusion loading with source index filtering. |

### Shared modules (copied into the image at build time)

| Module | Purpose |
|--------|---------|
| `pipeline_common.py` | ODBC connection string conversion, queue message parsing, `load_step_config`, `mark_step_started`. |
| `pipeline_worker.py` | `tracked_processing` context manager (Sentry transactions + duration metrics) and `WorkerMetrics` (success/error counters + resource collection). |
| `queue_worker.py` | Shared rolling queue-consumer loop with in-flight caps, rolling scheduling, and automatic visibility renewal. |
| `health_probe.py` | TCP health probe on a configurable port for Container App startup probes. |
| `sentry_config.py` | Shared Sentry SDK initialization with environment tags and noise filtering. |
| `resource_metrics.py` | Background daemon thread for CPU, memory, and disk metrics. |

## Environment Variables

### Required

| Variable | Source | Description |
|----------|--------|-------------|
| `SQL_CONNECTION_STRING` | Key Vault secret `sql-connection-string` | ADO.NET-style connection string to the pipeline SQL Server database. Converted to ODBC format at runtime. |
| `ELASTICSEARCH_URL` | Key Vault secret `elasticsearch-url` | Elasticsearch Serverless endpoint URL. |
| `ELASTICSEARCH_USERNAME` | Key Vault secret `elasticsearch-username` | Basic auth username for Elasticsearch. |
| `ELASTICSEARCH_PASSWORD` | Key Vault secret `elasticsearch-password` | Basic auth password for Elasticsearch. |
| `QUEUE_STORAGE_ACCOUNT_NAME` | Terraform `env` | Azure Storage account name hosting the `indexing-tasks` queue. |

### Optional (with defaults)

| Variable | Default | Description |
|----------|---------|-------------|
| `QUEUE_NAME` | `indexing-tasks` | Azure Storage Queue name to poll. |
| `CONCURRENT_WORKERS` | `4` (overridden to `20` in Terraform) | Number of threads in the processing pool. |
| `VISIBILITY_TIMEOUT` | `300` | Seconds before a dequeued message becomes visible again. |
| `POLL_INTERVAL` | `0.5` | Seconds between queue polls when idle or waiting for futures. |
| `MAX_IN_FLIGHT` | Same as `CONCURRENT_WORKERS` | Maximum messages being processed concurrently. |
| `VISIBILITY_RENEW_INTERVAL` | 50% of `VISIBILITY_TIMEOUT` (clamped 15-120s) | Seconds between visibility renewal attempts for in-flight messages. |
| `HEALTH_PORT` | `8081` | TCP port for the startup health probe. |
| `SENTRY_DSN` | (empty) | Sentry DSN. When empty, Sentry is disabled (safe for local dev). |
| `SENTRY_ENVIRONMENT` | `dev` | Sentry environment tag. |
| `SENTRY_TRACES_SAMPLE_RATE` | `1.0` | Fraction of transactions sent to Sentry. |

## Deployment

The indexing worker runs as an **Azure Container App** with KEDA-based autoscaling.

- **Scaling**: `min_replicas = 0`, `max_replicas = 1`. KEDA monitors the `indexing-tasks` queue and scales from 0 to 1 when the queue length exceeds 3.
- **Resources**: 1 vCPU, 2 GiB memory.
- **Startup probe**: TCP check on port 8081. The health probe listener opens only after all initialization succeeds.
- **Guard condition**: The Container App is only created when both `enable_extraction_pipeline` and `elastic_cloud_api_key` are set in Terraform variables.
- **RBAC**: The Container App's managed identity is granted `AcrPull` (container registry), `Key Vault Secrets User` (secrets), and `Storage Queue Data Contributor` (queue access).

### Build and deploy

Deployment is handled by the reusable GitHub Actions workflow at `.github/workflows/build-deploy-app.yml`, triggered by `.github/workflows/deploy-indexing-worker.yml`.

Triggers:
- Push to `main` touching `applications/indexing_worker/**` or any of the shared modules (`health_probe.py`, `pipeline_common.py`, `pipeline_worker.py`, `queue_worker.py`, `resource_metrics.py`, `sentry_config.py`).
- Manual trigger via `workflow_dispatch`.

The build uses Docker with a named build context `shared=applications/shared` so the Dockerfile can `COPY --from=shared` the shared modules.

## Pipeline Context

The indexing worker is the **last step** in the five-step document processing pipeline:

```
extraction -> field_extraction -> chunking -> embedding -> indexing
```

It depends on outputs from multiple upstream steps:

| Upstream Step | Data Used |
|--------------|-----------|
| **chunking** | `chunking_outputs` table: chunk content, hierarchy paths, breadcrumbs, chunk types, heading line counts. |
| **embedding** | `embedding_runs` + `embedding_outputs` tables: model name, vector dimensions, binary embedding vectors per chunk. |
| **field_extraction** | `field_extraction_outputs` table (optional): LLM-extracted document fields (e.g., `document_language`), included in the ES document when `include_field_extraction` is enabled in step config. |
| **anonymisation** | `anonymisation_outputs` table (optional): when anonymised chunks exist for a `row_key`, they are preferred over the raw chunking output. |

The step config (stored in `document_step_state.config` as JSON) controls behavior per document, including:
- `index_name` -- target Elasticsearch index.
- `chunk_types` -- which chunk types to index (default: `["CLAUSE", "BODY"]`).
- `metadata_fields` -- document metadata columns to include (maps `source` column to `es_field` with `es_type`).
- `include_field_extraction` / `field_extraction_fields` -- whether and which field extraction values to add.
- `breadcrumb_separator` -- separator for the breadcrumb trail in `content_with_context` (default: `" | "`).

## SQL Tables

| Table | Role |
|-------|------|
| `document_step_state` | Read step config; write `is_done`, `error`, `started_at`, `completed_at`. |
| `chunking_outputs` | Read chunk content, hierarchy paths, breadcrumbs. |
| `anonymisation_outputs` | Read anonymised chunk variants (preferred over raw chunks). |
| `embedding_runs` | Read embedding model and vector dimensions. |
| `embedding_outputs` | Read binary embedding vectors per chunk. |
| `field_extraction_outputs` | Read LLM-extracted document fields. |
| `document_metadata` | Read source metadata columns (via the active-documents view). |
| `document_search_exclusions` | Read active document/chunk exclusions scoped to the target index. |
| `indexing_outputs` | Write indexing results (MERGE upsert): index name, counts, errors. |

## Elasticsearch Index Mapping

The worker creates or updates the target index mapping automatically. Core fields:

| Field | ES Type | Description |
|-------|---------|-------------|
| `content` | `text` | Raw chunk text. |
| `content_en` | `text` (english analyzer) | Content routed here for English documents. |
| `content_de` | `text` (german analyzer) | Content routed here for German documents. |
| `content_with_context` | `text` | Breadcrumb trail prepended to chunk content. |
| `content_with_context_en` | `text` (english analyzer) | Contextualized content for English documents. |
| `content_with_context_de` | `text` (german analyzer) | Contextualized content for German documents. |
| `content_vector` | `dense_vector` (cosine) | Embedding vector. Dimensions set from the embedding model output. |
| `row_key` | `keyword` | Source document identifier. |
| `chunk_index` | `integer` | Position of the chunk within the document. |
| `chunk_type` | `keyword` | Chunk classification (e.g., `CLAUSE`, `BODY`). |
| `breadcrumb` | `keyword` | Array of ancestor heading labels. |
| `hierarchy_path` | `keyword` | Dot-separated position in the document tree (e.g., `1.0.2`). |
| `heading_line_count` | `integer` | Number of heading lines in the chunk. |
| `document_language` | `keyword` | Detected language: `ENGLISH`, `GERMAN`, `ENGLISH_GERMAN_MIXED`, or `OTHER`. |

Additional metadata and field extraction fields are added dynamically based on step config.

## Language Detection

Document language is classified as `ENGLISH`, `GERMAN`, `ENGLISH_GERMAN_MIXED`, or `OTHER` using a multi-stage approach:

1. **Field extraction override**: If the upstream field extraction step produced a language label, it takes precedence.
2. **Segment-based classification**: Chunks are split into sentence-like segments, evenly sampled, and classified with `py3langid`. Character counts per language determine the result, with mixed-language detection when both English and German have significant representation.
3. **Window sampling**: If segments are inconclusive, three evenly-spaced character windows from the concatenated text are classified.
4. **Fallback**: The first 5000 characters are classified with a lower confidence threshold.

Content is routed to language-specific Elasticsearch fields (`content_en`, `content_de`) so that the appropriate analyzer is applied at query time. Mixed-language documents populate both English and German fields.

## Local Development

### Prerequisites

- Python 3.11+
- ODBC Driver 18 for SQL Server
- Access to the pipeline SQL Server database
- Access to an Elasticsearch instance

### Running tests

```bash
cd applications/indexing_worker
python -m pytest tests/ -v
```

The tests use mocks and do not require database or Elasticsearch connectivity.

### Running locally

Set the required environment variables and run:

```bash
export SQL_CONNECTION_STRING="Server=...;Initial Catalog=...;User ID=...;Password=..."
export ELASTICSEARCH_URL="https://..."
export ELASTICSEARCH_USERNAME="..."
export ELASTICSEARCH_PASSWORD="..."
export QUEUE_STORAGE_ACCOUNT_NAME="REDACTED"

# From the repository root (so shared modules are on PYTHONPATH)
PYTHONPATH=applications/shared:applications python -m indexing_worker.main
```

### Building the Docker image

```bash
cd applications
docker build \
  -f indexing_worker/Dockerfile \
  --build-context shared=shared \
  indexing_worker
```
