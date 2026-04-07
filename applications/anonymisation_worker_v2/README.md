# Anonymisation Worker v2

## Overview

The anonymisation worker is a document-processing pipeline step that removes personally identifiable information (PII) from text. It consumes messages from an Azure Storage Queue (`anonymisation-tasks`), loads previously chunked or extracted document text from SQL Server, runs a two-pass anonymisation process (regex-based pattern matching followed by LLM-based entity extraction), and writes the redacted output back to SQL.

The worker is designed specifically for legal and M&A documents -- primarily German and EU-jurisdiction contracts, SPAs, and NDAs. It maintains a cipher map that assigns stable, deterministic replacement labels (e.g. `PERSON_A`, `COMPANY_B`, `COURT`) to each identified entity across all chunks of a document, ensuring consistent anonymisation throughout.

## Architecture

### Two-Pass Anonymisation Pipeline

Each document flows through the following stages:

1. **Input Loading** -- Prefer chunking output from the `chunking_outputs` table. If no chunks exist, fall back to raw extracted text from `extraction_outputs`, treating the entire text as a single chunk.

2. **Pass 1: Regex PII Removal** (`regex_patterns.py`) -- Pre-cleans structured PII using German/EU-specific regular expressions before the text reaches the LLM. Targets: Handelsregisternummern, Steuernummern, EU VAT IDs, IBANs, BIC/SWIFT codes, phone numbers, email addresses, postal codes with city names, German-format dates, ID card numbers, and social security numbers.

3. **Pass 2: LLM Entity Extraction** (`entity_extractor.py`) -- Sends each chunk (with surrounding context from adjacent chunks) to an LLM with a structured system prompt. The LLM identifies PII entities across 12 categories: `PERSON`, `COMPANY`, `COURT`, `ADDRESS`, `LOCATION`, `DATE`, `NUMBER`, `AMOUNT`, `PRODUCT`, `EMAIL`, `PHONE`, `URL`. Responses are validated against the source text and filtered to exclude legal/structural terms.

4. **Fuzzy Replacement** (`fuzzy_matcher.py`) -- All discovered entities (from both passes) are matched against the original chunk text using Unicode-aware regex with fuzzy fallback (Levenshtein distance). Company name variants (stripping corporate suffixes like GmbH, AG, Ltd) are derived automatically. Overlapping matches are resolved by keeping the longest span.

5. **Final Entity Sweep** -- After all chunks are processed, a final pass re-scans every chunk for entities that were first discovered in later chunks, ensuring document-wide consistency.

6. **Result Persistence** (`sql_client.py`) -- Anonymised chunks, run metadata (token usage, entity counts, cipher map), and step completion status are written in a single SQL transaction.

### Processing Modes

The worker supports two processing modes, controlled by `step_config.mode`:

- **`document_ciphers`** (default) -- Sequential processing with a shared cipher mapper across all chunks. Each entity gets a unique label like `COMPANY_A`, `PERSON_B`. Entities discovered later are back-propagated via the final sweep.

- **`parallel_generic`** -- Parallel processing of chunks with generic type-level labels (e.g. `COMPANY`, `PERSON` instead of `COMPANY_A`). Each chunk is processed independently in its own thread. Faster for large documents where entity-level distinction is not required.

### Concurrency Model

The main loop uses a `ThreadPoolExecutor` with configurable worker count (default 10). It polls the Azure Storage Queue in batches of up to 16 messages, distributes them to the thread pool, and manages message visibility renewal for long-running tasks. The shared `queue_worker.run_worker_loop` handles the orchestration, including in-flight limiting and graceful shutdown on SIGTERM/SIGINT.

## Key Files

| File | Purpose |
|------|---------|
| `main.py` | Entry point. Configures logging, Sentry, signal handlers, and runs the queue worker loop. |
| `anonymiser.py` | Orchestrates the two-pass anonymisation for a full document. Contains `CipherMapper` for entity-to-cipher assignment and the final entity sweep. |
| `entity_extractor.py` | Builds LLM prompts, calls the LLM, parses JSON responses, and validates extracted entities against the source text. |
| `llm_client.py` | OpenAI-compatible client with retry logic (exponential backoff up to 5 minutes), rate limiter integration, and per-provider client caching. |
| `provider_settings.py` | Resolves LLM provider configuration (Azure OpenAI, OpenAI, Qwen, or custom) from step config and environment variables. |
| `regex_patterns.py` | German/EU PII regex patterns for pass-1 pre-cleaning. |
| `fuzzy_matcher.py` | Fuzzy string matching (fuzzywuzzy), company name variant derivation, overlap resolution, and text replacement. |
| `text_utils.py` | Unicode normalization, context window building, sub-chunking for oversized text, and the skip-term filter (legal/structural terms that must never be redacted). |
| `queue_client.py` | Azure Storage Queue client with receive, delete, and visibility renewal operations. |
| `sql_client.py` | SQL Server operations: loading input data, saving anonymisation results (MERGE into `anonymisation_runs`, INSERT into `anonymisation_outputs`), and recording errors. |
| `prompts/system_prompt.txt` | LLM system prompt defining extraction rules, entity type definitions, and the precision-over-aggression principle. |
| `prompts/extraction_prompt.txt` | LLM user prompt template with placeholders for existing cipher mappings and chunk text. |

## Environment Variables

### Required

| Variable | Description |
|----------|-------------|
| `SQL_CONNECTION_STRING` | ADO.NET connection string for Azure SQL Server (via Key Vault secret `sql-connection-string`). |
| `QUEUE_STORAGE_ACCOUNT_NAME` | Azure Storage Account name for the task queue. Authenticated via managed identity (`DefaultAzureCredential`). |

### LLM Provider Configuration

| Variable | Description |
|----------|-------------|
| `LLM_PROVIDER` | LLM provider: `azure` (default), `openai`, `qwen`, or `custom`. Can be overridden per-document via `step_config.llm_provider`. |
| `LLM_MODEL` / `MODEL_NAME` | Model name (default: `gpt-5-nano`). `MODEL_NAME` takes precedence over `LLM_MODEL`. |
| `AZURE_OPENAI_ENDPOINT` / `LLM_BASE_URL` | Azure OpenAI endpoint URL. `LLM_BASE_URL` is the legacy fallback. |
| `AZURE_OPENAI_API_KEY` | API key for Azure OpenAI (via Key Vault secret `azure-openai-api-key`). |
| `OPENAI_API_KEY` | API key for OpenAI or fallback for Azure (via Key Vault secret `openai-api-key`). |
| `REASONING_EFFORT` | Optional reasoning effort parameter passed to the model (e.g. `low`, `medium`, `high`). |
| `QWEN_API_BASE` | Base URL for Qwen provider. |
| `QWEN_API_KEY` | API key for Qwen provider. |
| `QWEN_MODEL` | Model name for Qwen provider. |

### Worker Tuning

| Variable | Default | Description |
|----------|---------|-------------|
| `QUEUE_NAME` | `anonymisation-tasks` | Azure Storage Queue name to poll. |
| `CONCURRENT_WORKERS` | `10` | Thread pool size for parallel message processing. |
| `MAX_IN_FLIGHT` | Same as `CONCURRENT_WORKERS` | Maximum number of messages being processed concurrently. |
| `VISIBILITY_TIMEOUT` | `600` | Seconds before a dequeued message becomes visible again. |
| `POLL_INTERVAL` | `0.5` | Seconds between queue polls when idle. |
| `RATE_LIMIT_ENABLED` | `true` | Enable adaptive rate limiting for LLM API calls. |
| `VISIBILITY_RENEW_INTERVAL` | 50% of `VISIBILITY_TIMEOUT` (clamped 15-120s) | How often to renew message visibility while processing. |

### Step Config Overrides (via `document_step_state.step_config`)

These settings can be configured per-document via the pipeline rule system:

| Key | Default | Description |
|-----|---------|-------------|
| `mode` | `document_ciphers` | Processing mode: `document_ciphers` or `parallel_generic`. |
| `chunk_types` | All types | List of chunk types to process (e.g. `["BODY"]`). Others are passed through unchanged. |
| `include_regex` | `true` | Whether to run the regex pre-cleaning pass. |
| `fuzzy_threshold` | `85` | Fuzzy match threshold (0-100, 100 = exact only). |
| `max_chunk_chars` | `16000` | Maximum characters per sub-chunk sent to the LLM. |
| `overlap_chars` | `500` | Characters of context from adjacent chunks. |
| `parallel_workers` | `4` | Thread count for `parallel_generic` mode. |
| `llm_provider` | From env | Override the LLM provider. |
| `llm_model` | From env | Override the LLM model. |
| `llm_endpoint` | From env | Override the LLM endpoint. |
| `llm_api_key_env` | `OPENAI_API_KEY` | Environment variable name containing the API key. |
| `reasoning_effort` | From env | Override reasoning effort. |

### Observability

| Variable | Description |
|----------|-------------|
| `SENTRY_DSN` | Sentry DSN for error tracking and performance monitoring. Empty string disables Sentry. |
| `SENTRY_ENVIRONMENT` | Sentry environment tag (e.g. `dev`). |
| `SENTRY_TRACES_SAMPLE_RATE` | Sentry transaction sampling rate (0.0 to 1.0). |
| `HEALTH_PORT` | Port for the HTTP health probe (default set in shared module). |

## Deployment

The worker runs as an **Azure Container App** managed by Terraform, gated behind the `enable_extraction_pipeline` feature flag.

**Infrastructure:**
- Container: 1 CPU, 2 GiB memory
- Scaling: 0 to 1 replicas (queue-based autoscaling, triggers at 3 messages in `anonymisation-tasks` queue)
- Identity: System-assigned managed identity with roles for ACR Pull, Key Vault Secrets User, Storage Queue Data Contributor, and Cognitive Services OpenAI User

**CI/CD:**
The deploy workflow (`.github/workflows/deploy-anonymisation-worker-v2.yml`) triggers on pushes to `main` that modify files under `applications/anonymisation_worker_v2/` or any of the shared modules it depends on. It uses the reusable `build-deploy-app.yml` workflow to build the Docker image, push to ACR, and update the Container App.

**Docker build:**
The Dockerfile uses `python:3.11-slim`, installs the Microsoft ODBC 18 driver for SQL Server connectivity, and copies shared modules (`health_probe.py`, `sentry_config.py`, `pipeline_common.py`, `queue_worker.py`, `rate_limiter.py`, `llm_span.py`) from the `applications/shared/` build context.

## Dependencies

**Python packages** (`requirements.txt`):
- `azure-identity` -- Managed identity authentication for Azure services
- `azure-storage-queue` -- Azure Storage Queue client
- `openai` -- OpenAI-compatible API client (used for Azure OpenAI, OpenAI, and custom providers)
- `pyodbc` -- SQL Server connectivity (with ODBC 18 driver)
- `tenacity` -- Retry logic with exponential backoff
- `fuzzywuzzy` + `python-Levenshtein` -- Fuzzy string matching for entity replacement
- `sentry-sdk` -- Error tracking and performance monitoring

**Shared modules** (from `applications/shared/`):
- `pipeline_common.py` -- ODBC connection string parsing, queue message parsing, step config loading, step state management
- `queue_worker.py` -- Generic queue worker loop with visibility renewal and error classification
- `rate_limiter.py` -- Adaptive rate limiter that reacts to 429 responses and token budget headers
- `health_probe.py` -- HTTP health endpoint for Container App startup probes
- `sentry_config.py` -- Sentry SDK initialization
- `llm_span.py` -- OpenTelemetry-compatible LLM request span instrumentation

## Pipeline Integration

The anonymisation step sits in the document processing DAG as an **optional soft dependency**:

```
extraction --> chunking --> embedding --> indexing
                  |                        ^
                  +--> anonymisation -------+  (soft dep)
```

- **Input**: Reads from `chunking_outputs` (preferred) or `extraction_outputs` (fallback)
- **Output**: Writes to `anonymisation_outputs` (anonymised chunks) and `anonymisation_runs` (run metadata with cipher map)
- **Trigger**: Messages arrive on the `anonymisation-tasks` Azure Storage Queue, placed there by the pipeline DAG trigger (`trg_step_state_enqueue`) when the chunking step completes
- **Downstream**: The indexing worker has a soft dependency on anonymisation -- it can proceed without it, but will incorporate anonymised content when available
- **Step state**: Updates `document_step_state` with `is_done = 1` on success or records errors on failure

## SQL Tables

| Table | Usage |
|-------|-------|
| `chunking_outputs` | Read -- source chunks (preferred input) |
| `extraction_outputs` | Read -- raw extracted text (fallback input) |
| `anonymisation_outputs` | Write -- anonymised chunk content with original chunk index mapping |
| `anonymisation_runs` | Write -- per-document run metadata (cipher map, entity counts, token usage, model info) |
| `document_step_state` | Read/Write -- step config loading, marking completion, recording errors |

## Local Development

### Running Tests

```bash
cd applications/anonymisation_worker_v2

# Install dev dependencies
pip install -r requirements-dev.txt

# Run tests (conftest.py stubs out external dependencies: sentry_sdk, openai, tenacity, fuzzywuzzy)
python -m pytest tests/ -v
```

The test suite (`tests/conftest.py`) creates lightweight stubs for all external dependencies, so tests run without network access, API keys, or a database connection. Tests exercise the core anonymisation logic by monkeypatching the entity extraction function.

### Running Locally

The worker requires a SQL Server database and an Azure Storage Queue. For local development:

```bash
# Set required environment variables
export SQL_CONNECTION_STRING="Server=localhost;Database=datamanager;..."
export QUEUE_STORAGE_ACCOUNT_NAME="your-storage-account"
export OPENAI_API_KEY="your-api-key"
export LLM_PROVIDER="openai"            # or "azure"
export LLM_MODEL="gpt-4o-mini"          # or your preferred model

# Optional tuning
export CONCURRENT_WORKERS=2
export RATE_LIMIT_ENABLED=true

# Ensure shared modules are on the Python path
export PYTHONPATH=/path/to/applications/shared:/path/to/applications

python -m anonymisation_worker_v2.main
```
