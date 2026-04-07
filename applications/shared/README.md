# Shared Pipeline Modules

Shared Python modules used by all pipeline workers in the Open Legal RAG document processing pipeline. These modules provide a consistent foundation for observability, queue consumption, rate limiting, and LLM instrumentation across every worker service.

## Distribution

These files are not installed as a Python package. Each worker's Dockerfile copies the specific modules it needs using BuildKit named contexts:

```dockerfile
# In the deploy workflow, the named context is declared:
#   build-contexts: shared=applications/shared

# In each worker's Dockerfile:
COPY --from=shared pipeline_worker.py ./pipeline_worker.py
COPY --from=shared queue_worker.py    ./queue_worker.py
# ... etc.
```

This keeps each worker image self-contained with no cross-service runtime dependencies.

## Modules

### `sentry_config.py`

Centralised Sentry SDK initialisation. Every service calls `init_sentry(service_name)` once at startup.

- **No-ops gracefully** when `SENTRY_DSN` is unset, making local development safe.
- Configures `traces_sample_rate`, structured logging (`enable_logs=True`), and the OpenAI integration (when available).
- Filters out noise: `_before_send` drops `CancelledError`, `KeyboardInterrupt`, and other shutdown exceptions. `_before_send_transaction` drops `/health` endpoint traces.
- Sets global scope attributes (`service.name`, `container.name`, `container.replica`) and tags (`container.revision`) so every event, transaction, and metric is filterable by instance.
- Suppresses verbose Azure SDK HTTP logging that would otherwise flood Sentry.

**Environment variables:** `SENTRY_DSN`, `SENTRY_ENVIRONMENT`, `SENTRY_RELEASE`, `SENTRY_TRACES_SAMPLE_RATE`, `SENTRY_INCLUDE_PROMPTS`, `CONTAINER_APP_NAME`, `CONTAINER_APP_REPLICA_NAME`, `CONTAINER_APP_REVISION`.

### `pipeline_worker.py`

Unified observability layer for the `process_message` hot path and per-worker lifecycle metrics.

**`tracked_processing(step, row_key)`** -- context manager that wraps the body of every worker's `process_message` function. It:

1. Sets Sentry context with the pipeline step and document `row_key`.
2. Opens a Sentry transaction (`op="pipeline.process"`).
3. Yields a `ProcessingTracker` instance for emitting custom metrics.
4. On successful exit, records `{step}.duration` as a distribution metric.

```python
def process_message(row_key: str, step_id: str) -> None:
    with tracked_processing(step_id, row_key) as tracker:
        # ... do work ...
        tracker.record("chunks", 42)
        tracker.record("blob_size", 1024, unit="byte")
        tracker.count("pages_skipped", 3)
```

`ProcessingTracker` provides:

| Method | Metric type | Example |
|--------|-------------|---------|
| `record(name, value, unit=)` | Distribution (`{step}.{name}`) | `tracker.record("blob_size", 1024, unit="byte")` |
| `count(name, value=1)` | Counter (`{step}.{name}`) | `tracker.count("retries")` |
| `elapsed` (property) | -- | Seconds since tracker creation |

**`WorkerMetrics`** -- instantiated once per worker in `main()` to handle success/error counters and the background resource-metrics collector.

```python
metrics = WorkerMetrics("chunking-worker", "chunking")
metrics.start_resource_collector()

# After each message:
metrics.on_success()           # -> {step}.documents_processed counter
metrics.on_transient_error()   # -> {step}.errors counter (error_type=transient)
metrics.on_permanent_error()   # -> {step}.errors counter (error_type=permanent)
```

All metrics are tagged with `step`, `container.name`, `container.replica`, and `container.revision`.

### `queue_worker.py`

Generic rolling queue-consumer loop with concurrency control and lease renewal. Workers call `run_worker_loop()` with callbacks instead of implementing their own polling logic.

**Key features:**

- **Fixed concurrency cap** (`max_in_flight`) with rolling slot refill -- new messages are fetched as soon as a slot opens, not in fixed batches.
- **Visibility timeout renewal** -- long-running jobs have their queue message lease extended automatically at `visibility_renew_interval`, preventing redelivery.
- **Three-way outcome dispatch** -- each completed future is routed to `on_success`, `on_transient_error` (message stays on queue for retry), or `on_permanent_error` (message removed, error persisted).

```python
run_worker_loop(
    is_running=lambda: running,
    queue=queue_client,
    submit_task=lambda msg: (executor.submit(process, msg), row_key, step_id),
    on_success=handle_success,
    on_transient_error=handle_transient,
    on_permanent_error=handle_permanent,
    transient_exceptions=(TimeoutError, ConnectionError),
    max_in_flight=4,
    visibility_timeout=300,
    poll_interval=5.0,
    receive_batch_limit=4,
    visibility_renew_interval=120.0,
    logger=logger,
)
```

The `QueueTask` dataclass tracks each in-flight message along with its `row_key`, `step_id`, and next renewal timestamp.

### `pipeline_common.py`

Shared utilities for queue message parsing, SQL connectivity, step config loading, and blob-existence tracking.

| Function | Purpose |
|----------|---------|
| `get_odbc_connection_string()` | Converts the ADO.NET-style `SQL_CONNECTION_STRING` env var to pyodbc format. |
| `parse_message(content, default_step_id)` | Parses queue messages in JSON, base64-encoded JSON, or plain-string formats. Returns `(row_key, step_id)`. |
| `load_step_config(row_key, step_id)` | Reads the `config` column from `document_step_state`. Handles double-encoded JSON. Returns a dict or `None`. |
| `set_blob_exists(row_key)` | Marks a document's blob as present in `document_system_state`. |
| `set_blob_missing(row_key)` | Marks a document's blob as missing in `document_system_state`. |
| `mark_step_started(row_key, step_id)` | Sets `started_at = SYSDATETIMEOFFSET()` on `document_step_state` so queue-wait and processing durations can be derived from SQL. |

### `resource_metrics.py`

Background daemon thread that periodically samples process-level resource utilisation and emits Sentry gauge metrics. Uses only the standard library (no psutil dependency).

**Collected metrics:**

| Metric | Source | Unit |
|--------|--------|------|
| `process.memory.rss` | `/proc/self/status` (Linux) or `getrusage` fallback | bytes |
| `process.memory.percent` | RSS / cgroup memory limit | percent |
| `process.cpu.percent` | `time.process_time()` delta over wall-clock delta | percent |
| `process.threads` | `threading.active_count()` | count |
| `process.open_fds` | `/proc/self/fd` (Linux only) | count |
| `disk.used`, `disk.percent` | `shutil.disk_usage()` for configured paths | bytes / percent |

The sampling interval defaults to 30 seconds and is configurable via the `RESOURCE_METRICS_INTERVAL` environment variable. The collector is a no-op when `SENTRY_DSN` is unset.

```python
from resource_metrics import start_resource_metrics

stop = start_resource_metrics("chunking-worker", extra_tags={"step": "chunking"})
# ... on shutdown:
stop()
```

Workers typically do not call this directly -- `WorkerMetrics.start_resource_collector()` wraps it.

### `rate_limiter.py`

Adaptive, header-driven rate limiter for Azure OpenAI API calls. Reads `x-ratelimit-remaining-tokens` and `x-ratelimit-remaining-requests` from every response and paces `acquire()` calls accordingly.

- **No shared state required** -- when multiple replicas consume from the same rate-limit pool, each sees the remaining budget drop and slows down independently.
- **429 backoff** -- `record_429(retry_after_s)` blocks all threads until the retry-after window passes.
- **Kill switch** -- disabled via `RATE_LIMIT_ENABLED=false` env var (or `enabled=False` in constructor).
- **Metrics** -- emits `rate_limiter.acquire_wait` (distribution), `rate_limiter.tokens_consumed` (counter), `rate_limiter.remaining_tokens` (gauge), `rate_limiter.utilization` (gauge), and `rate_limiter.throttled` (counter).

Also exports `estimate_tokens(text, completion_estimate)` for rough token budgeting (chars/4 + 10% buffer).

### `llm_span.py`

Sentry span helper for manual LLM call instrumentation, following the `gen_ai.*` semantic conventions.

**`llm_request_span(model, ...)`** -- context manager that creates a `gen_ai.request` span and yields an `LLMSpanRecorder`.

```python
with llm_request_span("gpt-5-nano", max_tokens=4096) as rec:
    response = client.chat.completions.create(...)
    rec.record_usage(response.usage)
    rec.record_response(response.choices[0].message.content)
    rec.record_reasoning(getattr(response.choices[0].message, "reasoning_content", None))
```

`LLMSpanRecorder` captures:

- Token counts: `input_tokens`, `output_tokens`, `reasoning_tokens`, `cached_tokens`.
- Reasoning text length with estimated token fallback when the API does not report `reasoning_tokens`.
- Input messages and response text (only when `SENTRY_INCLUDE_PROMPTS=true`).

### `health_probe.py`

Minimal TCP health probe for queue workers that do not run an HTTP server. Opens a TCP listener on a configurable port (`HEALTH_PORT`, default `8081`) in a daemon thread.

Container Apps startup probes connect to this port to determine if the worker initialised successfully. If the worker crashes during import or setup, the port never opens and the probe fails -- causing the revision to be marked as Failed rather than looping.

```python
from health_probe import start_health_probe

# Call AFTER successful initialisation:
start_health_probe()
```

## Module Usage by Service

| Module | extraction | chunking | embedding | field_extraction | indexing | anonymisation_v2 | agentic_chunker | ws-orchestrator | ws-worker |
|--------|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| `sentry_config.py` | x | x | x | x | x | x | x | x | x |
| `resource_metrics.py` | x | x | x | x | x | -- | x | x | x |
| `pipeline_worker.py` | x | x | x | x | x | -- | -- | -- | -- |
| `queue_worker.py` | x | x | x | x | x | x | -- | -- | -- |
| `pipeline_common.py` | x | x | x | x | x | x | -- | -- | -- |
| `health_probe.py` | x | x | x | x | x | x | -- | -- | -- |
| `rate_limiter.py` | -- | x | x | x | -- | x | -- | -- | -- |
| `llm_span.py` | -- | x | -- | x | -- | x | x | -- | -- |

## Dependencies

These modules require only:

- **`sentry-sdk>=2.44.0`** -- uses the trace-connected metrics API (`sentry_sdk.metrics.count`, `.distribution`, `.gauge` with `attributes=`).
- **`pyodbc`** -- for SQL Server connectivity in `pipeline_common.py`.
- **Python standard library** -- `threading`, `time`, `os`, `socket`, `shutil`, `json`, `base64`, `re`, `logging`, `resource`, `concurrent.futures`.

No other third-party packages are required by the shared modules themselves.
