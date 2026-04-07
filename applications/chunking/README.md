# Chunking Service

The chunking service splits extracted document text into semantically meaningful, hierarchically structured chunks suitable for embedding and retrieval-augmented generation (RAG). It sits in the middle of the Open Legal RAG document processing pipeline, consuming output from the **extraction** step and producing chunks consumed by the **embedding** step.

The service ships three components that serve different roles: a production **chunking_worker** that polls an Azure Storage Queue and writes results to SQL, an **agentic_chunker** library and FastAPI server that uses LLM-generated templates to chunk documents, and a **line_hierarchy_chunker** that takes a breadth-first, level-by-level approach to hierarchy discovery. All three share the same OpenAI SDK dependency and produce output in a compatible chunk schema.

---

## Table of Contents

1. [Architecture Overview](#architecture-overview)
2. [Chunking Approaches](#chunking-approaches)
3. [Key Files](#key-files)
4. [How It Works](#how-it-works)
5. [Environment Variables and Configuration](#environment-variables-and-configuration)
6. [Per-Rule Configuration](#per-rule-configuration)
7. [Deployment](#deployment)
8. [Pipeline Integration](#pipeline-integration)
9. [API Endpoints](#api-endpoints)
10. [Local Development](#local-development)
11. [Testing](#testing)
12. [Dependencies](#dependencies)

---

## Architecture Overview

```
                     Azure Storage Queue
                       (chunking-tasks)
                            |
                            v
                    +----------------+
                    | chunking_worker|  <-- production worker (Container App)
                    |   main.py      |
                    +-------+--------+
                            |
                  +---------+---------+
                  |                   |
            fixed mode           llm mode
            (no LLM)          (uses agentic_chunker)
                  |                   |
                  v                   v
         Simple N-line       +------------------+
         splitting           | agentic_chunker  |
                             |   core/executor  |
                             |   llm/client     |
                             +--------+---------+
                                      |
                               LLM generates a
                             ChunkingTemplate JSON
                                      |
                                      v
                             ChunkingExecutor applies
                             template rules to text
                                      |
                              (optional rechunking
                               of oversized chunks)
                                      |
                                      v
                             Chunks written to SQL
                          (chunking_runs, chunking_outputs,
                           document_step_state)
```

The **line_hierarchy_chunker** is a standalone FastAPI service that provides an alternative chunking strategy. It exposes the same `/api/chunk` and `/api/process` endpoints and can be used interchangeably.

---

## Chunking Approaches

### 1. Fixed Mode (`chunking_worker/chunker.py :: _fixed_chunk`)

The simplest strategy. Splits the document into chunks of N lines (default 30, configurable via `FIXED_CHUNK_LINES` or per-rule `fixed_chunk_lines`). No LLM calls are made. Every chunk gets `chunk_type: "BODY"` and `rule_type: "fixed_split"`.

Use case: cost-free baseline, testing, or documents where semantic structure is irrelevant.

### 2. LLM / Agentic Mode (`agentic_chunker/`)

The primary production strategy. An LLM (typically an OpenAI-compatible model) reads the line-numbered document and outputs a structured `ChunkingTemplate` -- a recursive tree of rules that describe how to split the document.

Three rule types are available:
- **line_range** -- select an explicit range of lines (the default and most common).
- **regex_split** -- split on lines matching a regex pattern.
- **predefined_split** -- split using a named preset from `chunker.toml` (e.g. `NUMBERED_CLAUSE_DOT`, `DECIMAL_SUB_CLAUSE`).

Rules can nest via `children`, allowing arbitrarily deep hierarchical chunking that mirrors document structure (sections, sub-clauses, lettered items, roman numerals).

After the initial template is generated and executed, an optional **rechunking** pass identifies oversized leaf chunks and recursively calls the LLM to split them further (controlled by `RECHUNK_ENABLED`, `RECHUNK_MAX_CHUNK_CHARS`, `RECHUNK_MAX_DEPTH`).

A modular **validation** system (11 rules in `validation.py`) checks each template before accepting it. Failed validation triggers an automatic retry where the LLM receives structured feedback about what to fix.

### 3. Line Hierarchy Chunker (`line_hierarchy_chunker/`)

An alternative approach that discovers hierarchy **one level at a time** using breadth-first traversal. Instead of asking the LLM to produce a full template in one shot, it:

1. Starts with the whole document as a single root scope.
2. Asks the LLM to identify only the next child level (e.g. top-level sections).
3. For each resulting segment, asks the LLM to identify its children, and so on.
4. Stops when a chunk drops below the configured token threshold or reaches max depth.
5. Falls back to fragment-level (sub-line) splitting for single lines that are still too large.

This approach is more robust for deeply nested or irregular documents. It runs on port 8011 by default.

---

## Key Files

### chunking_worker/ (production worker)

| File | Purpose |
|---|---|
| `main.py` | Entry point. Polls the Azure Storage Queue, dispatches to `chunk_document`, manages thread pool, signal handling, and Sentry integration. |
| `chunker.py` | Orchestration layer. Selects fixed or LLM mode, wraps the agentic_chunker core, handles rechunking, and returns the chunk dict. |
| `queue_client.py` | Thin wrapper around `azure.storage.queue.QueueClient` with visibility renewal support. |
| `sql_client.py` | Reads `extraction_outputs`, writes to `chunking_runs`, `chunking_outputs`, and `document_step_state`. |
| `Dockerfile` | Production image. Installs ODBC Driver 18, copies shared modules and the agentic_chunker library. |
| `requirements.txt` | Runtime dependencies (azure-storage-queue, pyodbc, openai, pydantic, sentry-sdk). |

### agentic_chunker/ (core library + API server)

| File | Purpose |
|---|---|
| `core/chunker.toml` | TOML config defining predefined regex patterns, chunk types, and the LLM prompt template. |
| `core/config.py` | Loads `chunker.toml` at import time. Builds the `PredefinedPattern` and `ChunkType` enums, the `PATTERN_REGISTRY`, and the base `PROMPT`. Provides helpers for extending enums and patterns with per-rule custom entries. |
| `core/models.py` | Pydantic models: `ChunkingTemplate`, `LineRange`, `RegexSplit`, `PredefinedSplit`, `ChunkRule`. Includes a `build_models()` factory for dynamic enum support. |
| `core/executor.py` | `ChunkingExecutor` -- recursive engine that applies a `ChunkingTemplate` to document text. Handles line_range slicing, regex splitting, predefined pattern resolution, heading extraction, and breadcrumb propagation. |
| `core/rechunker.py` | `rechunk_oversized()` -- identifies oversized leaf chunks and recursively calls the LLM to split them further. Parallelized with configurable concurrency. |
| `core/validation.py` | 11 validation rules (static + dynamic) and the `Validator` class. Checks bounds, regex validity, coverage, overlap, empty chunks, and maximum chunk size. Produces structured retry feedback for the LLM. |
| `llm/client.py` | `ChunkingClient` -- async OpenAI client that generates `ChunkingTemplate` via structured output (`beta.chat.completions.parse`). Handles validation retries, API retries with exponential backoff, token budget checks, and tracing. |
| `llm/prompt_builder.py` | Builds system prompts and annotates documents with line numbers for the LLM. |
| `llm/provider_settings.py` | Resolves provider-specific settings (azure, openai, qwen, custom) from per-rule config. |
| `llm/regex_registry.py` | `RegexRegistry` -- greenery-based self-learning regex system that groups equivalent patterns and promotes frequently-used ones as "learned presets" the LLM can reference by number. |
| `storage/settings.py` | `Settings` -- pydantic-settings class loading all configuration from environment variables. |
| `storage/persistence.py` | File-based persistence for the API server: saves original text, template, and chunks to timestamped directories. |
| `storage/debug_trace.py` | `DebugTracer` -- writes intermediate artifacts (LLM requests, responses, validation results, chunks) to disk for local debugging. Controlled by `CHUNKING_DEBUG_DIR`. |
| `api/app.py` | FastAPI application with `/api/chunk` (Azure skill), `/api/process` (manual), `/health`, `/documents`, and `/samples` endpoints. |
| `api/models.py` | Pydantic request/response models including the Azure AI Search Custom Web API Skill schema. |
| `api/queue.py` | Internal async work queue with backpressure (fixed worker pool, per-item TTL). |
| `api/web_ui.py` | Optional Jinja2-based web UI for viewing chunked documents with depth-colored line annotations. |
| `Dockerfile` | API server image. Runs uvicorn on port 8000. |
| `docker-compose.yml` | Local development compose with volume mounts for data and samples. |
| `process_samples.py` | CLI script that processes 10 sample NDA documents through the LLM pipeline for benchmarking. |

### line_hierarchy_chunker/ (alternative chunker)

| File | Purpose |
|---|---|
| `core/service.py` | `LineHierarchyChunker` -- breadth-first chunking service with parallel scope discovery. |
| `core/document.py` | `DocumentIndex` -- maps line ranges to character offsets and builds `ChunkNode` instances. |
| `core/boundaries.py` | Robust fragment boundary matching using Unicode normalization. |
| `core/models.py` | `ChunkNode`, `ChunkingRun`, `ChunkingStats` data classes. |
| `llm/client.py` | `HierarchyLLMClient` -- structured output calls for next-level detection and fragment splitting. |
| `llm/prompts.py` | Prompt builders for line-level and fragment-level discovery. Loads the shared `chunker.toml` catalog. |
| `llm/models.py` | `NextLevelResponse`, `FragmentBoundaryResponse` -- Pydantic structured output models. |
| `api/app.py` | FastAPI app with `/api/chunk`, `/api/process`, `/health` endpoints. Includes a local template executor for re-executing saved templates. |
| `settings.py` | Environment-backed settings (split threshold, max depth, parallelism, LLM config). |
| `Dockerfile` | API server image. Runs uvicorn on port 8011. |

### tests/

| File | Purpose |
|---|---|
| `test_per_rule_config.py` | Comprehensive tests for custom chunk types, custom presets, pattern registry merging, and per-rule config flow. |
| `test_recursive_rechunking.py` | Tests for the recursive rechunking engine using fake LLM clients. |
| `test_llm_error_details.py` | Tests for LLM error formatting and connection error handling. |

---

## How It Works

### Production Flow (chunking_worker)

1. The worker polls the `chunking-tasks` Azure Storage Queue for messages containing a `row_key`.
2. It loads the extracted text for that document from the `extraction_outputs` SQL table.
3. It loads any per-rule step configuration from `pipeline_rule_steps.step_config`.
4. Based on `chunking_mode` (from config or `CHUNKING_MODE` env var), it either:
   - **fixed**: splits into N-line chunks with no LLM call.
   - **llm**: sends the document to the LLM, gets a `ChunkingTemplate`, validates it, executes it, optionally rechunks oversized leaves, and produces the final chunk list.
5. Results are written atomically to SQL: `chunking_runs` (run metadata), `chunking_outputs` (one row per chunk), and `document_step_state` (marks the step as done).
6. The queue message is deleted on success. Transient errors (rate limits, timeouts) are retried via queue visibility. Permanent errors are logged to Sentry and recorded in `document_step_state.error`.

### Template Generation and Execution

The LLM receives a system prompt (from `chunker.toml`) describing the available rule types, predefined patterns, chunk types, and hierarchy guidelines. The document text is annotated with line numbers (`[1] first line`, `[2] second line`, ...) so the LLM can reference exact positions.

The LLM returns a structured `ChunkingTemplate` JSON that the `ChunkingExecutor` applies:
- **line_range** rules slice specific line ranges from the text.
- **regex_split** and **predefined_split** rules find all lines matching a pattern and create a chunk at each match boundary.
- Rules can nest via `children`, creating a tree. Children are applied independently inside each chunk produced by the parent.
- `heading_lines` marks leading lines as headings, which propagate through the breadcrumb trail to child chunks.

### Validation Loop

After parsing the LLM response, the `Validator` runs two phases:
1. **Static checks** (template inspection only): out-of-bounds line ranges, invalid regex, non-matching patterns, overlaps, duplicates.
2. **Dynamic checks** (after executing the template): line coverage, empty chunks, minimum chunk count.

If validation fails, the errors are formatted into a retry prompt and sent back to the LLM. This loop runs up to `max_retries` times (default 2).

---

## Environment Variables and Configuration

### chunking_worker

| Variable | Default | Description |
|---|---|---|
| `CHUNKING_MODE` | `fixed` | Default chunking mode: `fixed` or `llm`. |
| `FIXED_CHUNK_LINES` | `30` | Lines per chunk in fixed mode. |
| `CONCURRENT_WORKERS` | `20` | Thread pool size for concurrent message processing. |
| `VISIBILITY_TIMEOUT` | `600` | Queue message visibility timeout in seconds. When `SERVICE_TIER=flex`, the worker defaults this to `1200` unless you set it explicitly. |
| `POLL_INTERVAL` | `0.5` | Seconds between queue poll cycles. |
| `RATE_LIMIT_ENABLED` | `true` | Enable adaptive rate limiting for LLM calls. |
| `MAX_IN_FLIGHT` | `CONCURRENT_WORKERS` | Maximum concurrent in-flight tasks. |
| `QUEUE_STORAGE_ACCOUNT_NAME` | (required) | Azure Storage account hosting the queue. |
| `QUEUE_NAME` | `chunking-tasks` | Queue name. |

### agentic_chunker (LLM settings)

| Variable | Default | Description |
|---|---|---|
| `OPENAI_API_KEY` | `""` | OpenAI platform API key. |
| `AZURE_OPENAI_API_KEY` | `""` | Azure OpenAI API key. |
| `AZURE_OPENAI_ENDPOINT` | `None` | Azure OpenAI endpoint URL. |
| `OPENAI_API_BASE` | `None` | Custom OpenAI-compatible base URL. |
| `MODEL_NAME` | `gpt-5.4-mini` | Model name for template generation. |
| `REASONING_EFFORT` | `low` | Reasoning effort level for the model. |
| `TEMPERATURE` | `None` | Sampling temperature. Leave unset to avoid sending the parameter by default. |
| `SERVICE_TIER` | `None` | OpenAI service tier override. Set to `flex` to enable Flex processing on OpenAI requests. |
| `MAX_OUTPUT_TOKENS` | `60000` | Maximum output tokens per LLM call. |
| `MAX_CONTEXT_TOKENS` | `131072` | Maximum context window size for budget checks. |
| `MAX_API_RETRIES` | `10` | Maximum API-level retries (rate limits, timeouts). |
| `RETRY_BASE_DELAY` | `1.0` | Base delay for exponential backoff. |
| `RETRY_MAX_DELAY` | `120.0` | Maximum retry delay. |
| `LLM_TIMEOUT` | `600.0` | HTTP timeout for LLM requests (seconds). |
| `FLEX_LLM_TIMEOUT` | `900.0` | Minimum timeout used when `SERVICE_TIER=flex`. |

### Rechunking

| Variable | Default | Description |
|---|---|---|
| `RECHUNK_ENABLED` | `true` | Enable recursive rechunking of oversized chunks. |
| `RECHUNK_MODEL` | `gpt-5.4-nano` | Optional rechunk model override. Applied only when this env var is explicitly set. |
| `RECHUNK_MAX_CHUNK_CHARS` | `8000` | Maximum characters per leaf chunk before rechunking. Single-line oversized chunks are left as-is because the line-based rechunker cannot split them further. |
| `RECHUNK_MAX_DEPTH` | `3` | Maximum recursion depth for rechunking. |
| `RECHUNK_VALIDATION_RETRIES` | `2` | Validation retries during rechunking. |
| `RECHUNK_PARALLELISM` | `4` | Concurrent rechunk LLM calls. |

### Qwen / Alternative Provider

| Variable | Default | Description |
|---|---|---|
| `QWEN_API_BASE` | `""` | Qwen / RunPod API endpoint. |
| `QWEN_API_KEY` | `""` | Qwen API key. |
| `QWEN_MODEL` | `Qwen/Qwen3.5-35B-A3B-GPTQ-Int4` | Default Qwen model name. |

### API Server (agentic_chunker only)

| Variable | Default | Description |
|---|---|---|
| `ENABLE_WEB_UI` | `false` | Enable the Jinja2 debug web UI. |
| `API_HOST` | `0.0.0.0` | API bind host. |
| `API_PORT` | `8000` | API bind port. |
| `CORS_ORIGINS` | `*` | Comma-separated allowed CORS origins. |
| `PROCESS_API_KEY` | `""` | API key for the `/api/process` endpoint. |
| `QUEUE_WORKERS` | `20` | Internal async queue workers. |
| `QUEUE_MAX_SIZE` | `20` | Maximum queued items before backpressure. |
| `QUEUE_ITEM_TTL` | `200.0` | Per-item time-to-live in seconds. When `SERVICE_TIER=flex`, the API uses `QUEUE_ITEM_TTL + effective timeout` so queued flex requests do not expire mid-run. |
| `DATA_DIR` | `./data/chunker_output` | Directory for persisted documents. |

### Line Hierarchy Chunker

| Variable | Default | Description |
|---|---|---|
| `SPLIT_THRESHOLD_TOKENS` | `400` | Token threshold below which a scope is not split further. |
| `MAX_DEPTH` | `8` | Maximum hierarchy depth. |
| `DISCOVERY_PARALLELISM` | `32` | Concurrent LLM calls for scope discovery. |
| `DEFAULT_LLM_PROVIDER` | `openai` | Default provider (openai, azure, custom). |
| `MODEL_NAME` | `gpt-5-nano` | Model for hierarchy detection (lightweight is fine). |
| `API_PORT` | `8011` | Port for the line hierarchy chunker API. |

### Debug

| Variable | Default | Description |
|---|---|---|
| `CHUNKING_DEBUG_DIR` | `""` | When set, writes intermediate artifacts (LLM requests, responses, validation, chunks) to this directory. Leave empty in production. |

---

## Per-Rule Configuration

The pipeline supports per-rule configuration via `pipeline_rule_steps.step_config` (JSON). Each rule can override chunking behavior for the documents it matches. Supported keys:

| Key | Description |
|---|---|
| `chunking_mode` | Override the global chunking mode (`fixed` or `llm`). |
| `fixed_chunk_lines` | Override the line count for fixed mode. |
| `llm_provider` | LLM provider: `azure`, `openai`, `qwen`, or `custom`. If omitted, chunking now defaults to `openai`. |
| `llm_model` | Override the model name. |
| `llm_endpoint` | Custom endpoint URL (for `custom` provider). |
| `llm_api_key_env` | Environment variable name holding the API key. When set, that env var must exist; it no longer falls back to `OPENAI_API_KEY`. |
| `service_tier` | OpenAI service tier override, such as `flex`. |
| `reasoning_effort` | Override reasoning effort. |
| `temperature` | Override temperature. |
| `max_output_tokens` | Override max output tokens. |
| `max_context_tokens` | Override max context tokens. |
| `custom_chunk_types` | List of `{name, description}` dicts. Replaces default chunk types (REST is always kept). |
| `custom_presets` | List of `{name, description, regex}` dicts. Extends the default predefined pattern registry. |
| `additional_prompt` | Extra text appended to the system prompt. |
| `rechunk_max_chunk_chars` | Override the rechunk threshold. |
| `rechunk_max_depth` | Override the rechunk depth limit. |
| `rechunk_skip_types` | List of chunk types to exclude from rechunking. |
| `rechunk_parallelism` | Override rechunk parallelism. |
| `rechunk_validation_retries` | Override rechunk validation retries. |
| `rechunk_llm_mode` | `same` (reuse initial provider) or `override` (use rechunk-specific provider). |
| `rechunk_llm_provider` | Provider for rechunking when `rechunk_llm_mode=override`. |
| `rechunk_llm_model` | Model for rechunking when `rechunk_llm_mode=override`. |
| `rechunk_llm_service_tier` | Service tier for rechunking when `rechunk_llm_mode=override`. |
| `rechunk_additional_prompt` | Extra prompt text appended during rechunking. |

---

## Deployment

### chunking_worker

Deployed as an Azure Container App. The Dockerfile:

1. Installs ODBC Driver 18 for SQL Server (msodbcsql18).
2. Installs Python dependencies from `requirements.txt`.
3. Copies shared modules from `applications/shared/` (health_probe, sentry_config, pipeline_common, pipeline_worker, queue_worker, resource_metrics, rate_limiter, llm_span).
4. Copies the `agentic_chunker` core, llm, and storage packages.
5. Copies the chunking_worker package.
6. Runs `python -m chunking_worker.main`.

The worker authenticates to Azure Storage and SQL via `DefaultAzureCredential` (managed identity in production).

### agentic_chunker (API server)

Can be deployed as a standalone Container App or run locally with docker-compose. The Dockerfile runs `uvicorn agentic_chunker.api.app:app` on port 8000.

### line_hierarchy_chunker

Standalone FastAPI service. The Dockerfile copies from the repository root context and runs uvicorn on port 8011. Requires the `chunker.toml` from the agentic_chunker package for its prompt catalog.

---

## Pipeline Integration

In the larger DAG-driven pipeline:

```
extraction  -->  field_extraction (soft dep)
    |                   |
    v                   |
 chunking  <------------+
    |
    v
 embedding
    |
    v
 indexing
```

- **Input**: The chunking step reads from `extraction_outputs.extracted_text` (the full text extracted from the document by the extraction step).
- **Output**: Chunks are written to `chunking_outputs` (one row per chunk with content, position metadata, chunk_type, hierarchy_path, breadcrumb, etc.) and run metadata to `chunking_runs`.
- **Pipeline state**: The worker updates `document_step_state` to mark `is_done = 1`, which triggers the pipeline DAG to enqueue the next step (embedding).
- **Queue**: Messages arrive on the `chunking-tasks` Azure Storage Queue, placed there by a pipeline trigger when extraction completes and dependencies are satisfied.

### Chunk Output Schema

Each chunk written to `chunking_outputs` includes:

| Column | Description |
|---|---|
| `row_key` | Document identifier. |
| `chunk_index` | Zero-based position within the document. |
| `content` | The chunk text. |
| `chunk_type` | Semantic type (e.g. BODY, HEADER, REST). |
| `hierarchy_path` | Dot-separated path in the chunk tree (e.g. `0.1.2`). |
| `depth` | Nesting depth (0 = top-level). |
| `start_line` | First line number (1-indexed) in the original document. |
| `end_line` | Last line number. |
| `rule_type` | How the chunk was created (line_range, regex_split, predefined_split, fixed_split). |
| `pattern_used` | The pattern or preset name that produced this chunk. |
| `breadcrumb` | JSON array of ancestor heading texts for context. |
| `heading_line_count` | Number of leading lines that are heading text (0 if none). |

---

## API Endpoints

Both the agentic_chunker (port 8000) and line_hierarchy_chunker (port 8011) expose compatible endpoints.

### `POST /api/chunk` -- Azure AI Search Skill

Accepts the Azure Custom Web API Skill request envelope. Each record in `values` contains `{recordId, data: {text, template?}}`. Returns chunked output in the matching response envelope.

### `POST /api/process` -- Manual Chunking

Requires `X-API-Key` header (matching `PROCESS_API_KEY`). Accepts `{text, template?, config?}`. Supports `?mode=sync` (default, blocks until done) or `?mode=async` (returns a job_id for polling).

### `GET /api/jobs/{job_id}` -- Poll Async Job

Returns the status and result of an async processing job.

### `GET /health` -- Health Check

Returns service status, queue depth, and learned pattern count (agentic_chunker) or provider/model info (line_hierarchy_chunker).

### `GET /documents` -- List Processed Documents (agentic_chunker only)

Lists all documents persisted to disk.

### `GET /documents/{doc_id}` -- Document Detail (agentic_chunker only)

Returns the original text, template, and chunks for a specific document.

---

## Local Development

### Running the agentic_chunker API server

```bash
cd applications/chunking/agentic_chunker

# Create a virtual environment
python -m venv .venv
source .venv/bin/activate

# Install dependencies
pip install -r requirements-dev.txt

# Set environment variables
export OPENAI_API_KEY="your-key"
export CHUNKING_MODE="llm"              # or "fixed" for no-LLM testing
export ENABLE_WEB_UI="true"             # optional: enable the debug web UI
export PROCESS_API_KEY="dev-key"
export CHUNKING_DEBUG_DIR="./debug_output"  # optional: enable debug tracing

# Run the server
cd ..  # back to applications/chunking/
PYTHONPATH=. uvicorn agentic_chunker.api.app:app --reload --port 8000
```

Or with Docker Compose:

```bash
cd applications/chunking/agentic_chunker
OPENAI_API_KEY="your-key" docker compose up
```

### Running the line_hierarchy_chunker

```bash
cd applications/chunking/line_hierarchy_chunker
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

export OPENAI_API_KEY="your-key"
export PROCESS_API_KEY="dev-key"

uvicorn line_hierarchy_chunker.api.app:app --reload --port 8011
```

### Processing sample documents

The `agentic_chunker/process_samples.py` script processes 10 sample NDA documents through the LLM pipeline and prints a summary with token counts and cost estimates:

```bash
cd applications/chunking
PYTHONPATH=. python agentic_chunker/process_samples.py
```

### Debug Tracing

Set `CHUNKING_DEBUG_DIR=./debug_output` to write intermediate artifacts for every document processed. Each document gets a timestamped subdirectory containing sequentially numbered files:

- `01_input.txt` -- raw document text
- `02_llm_request_initial.json` -- LLM request metadata
- `03_llm_response_initial.json` -- LLM response with template
- `04_validation_initial.json` -- validation results
- `05_chunks_post_executor.json` -- chunks after template execution
- `06-N_rechunk_*` -- rechunking artifacts (if enabled)
- `final_template.json`, `final_chunks.json`, `summary.json`

---

## Testing

Tests are located in `applications/chunking/tests/` and `applications/chunking/agentic_chunker/tests/`.

```bash
cd applications/chunking

# Install dev dependencies
pip install -r agentic_chunker/requirements-dev.txt

# Run all tests
PYTHONPATH=. pytest tests/ agentic_chunker/tests/ -v

# Run specific test suites
PYTHONPATH=. pytest tests/test_per_rule_config.py -v        # per-rule config flow
PYTHONPATH=. pytest tests/test_recursive_rechunking.py -v   # rechunking engine
PYTHONPATH=. pytest tests/test_llm_error_details.py -v      # LLM error handling
```

The line_hierarchy_chunker has its own tests:

```bash
cd applications/chunking/line_hierarchy_chunker
pip install -r requirements-dev.txt
PYTHONPATH=. pytest tests/ -v
```

All tests are self-contained and do not make external API calls or require database access. LLM interactions are mocked using fake client classes.

---

## Dependencies

### Runtime (chunking_worker)

- `azure-storage-queue` >= 12.9.0 -- Azure Storage Queue SDK
- `azure-identity` >= 1.15.0 -- DefaultAzureCredential
- `pyodbc` >= 5.1.0 -- SQL Server connectivity (ODBC Driver 18)
- `openai` == 2.24.0 -- OpenAI SDK with structured output support
- `pydantic` / `pydantic-settings` -- configuration and model validation
- `greenery` -- regex equivalence grouping for the learned pattern registry
- `sentry-sdk` >= 2.44.0 -- error tracking and metrics

### Runtime (agentic_chunker API)

- `fastapi` / `uvicorn[standard]` -- ASGI web framework
- `jinja2` -- HTML templates for the debug web UI
- `python-multipart` -- form parsing support
- All chunking_worker runtime dependencies above

### Runtime (line_hierarchy_chunker)

- `openai` == 2.24.0
- `pydantic` / `pydantic-settings`
- `fastapi` / `uvicorn[standard]`
- `tomli` (Python < 3.11 only)

### Shared Modules (copied into Docker images)

- `pipeline_common.py` -- ODBC connection string builder, message parsing, step config loading
- `pipeline_worker.py` -- `tracked_processing()` context manager, `WorkerMetrics` class
- `queue_worker.py` -- generic queue worker loop with visibility renewal and backpressure
- `rate_limiter.py` -- adaptive rate limiter for LLM API calls
- `health_probe.py` -- HTTP health probe server
- `sentry_config.py` -- Sentry SDK initialization
- `resource_metrics.py` -- background resource usage collection
- `llm_span.py` -- Sentry span helpers for LLM requests

### Development

- `pytest` / `pytest-asyncio` -- test framework
- `httpx` -- HTTP client for API tests
