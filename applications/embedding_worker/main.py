"""Embedding worker -- polls Azure Storage Queue for row_keys,
loads chunks from SQL, runs Azure OpenAI embeddings, and writes
results back to SQL.

Designed for single-instance, high-concurrency operation.  Many threads
process documents in parallel while tenacity handles rate limits
with exponential backoff.  KEDA scales to 0 when the queue is empty and
to 1 when work arrives.
"""

import concurrent.futures
import logging
import os
import signal

import sentry_sdk
from embedding_worker.queue_client import EmbeddingQueueClient
from embedding_worker import sql_client
from embedding_worker.embedder import create_embedding_client, embed_chunks, TRANSIENT_ERRORS
from pipeline_common import parse_message, load_step_config, mark_step_started
from pipeline_worker import tracked_processing, WorkerMetrics
from queue_worker import QueueTask, run_worker_loop
from rate_limiter import AdaptiveRateLimiter
from health_probe import start_health_probe
from sentry_config import init_sentry

init_sentry("embedding-worker")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logging.getLogger("azure").setLevel(logging.WARNING)
logging.getLogger("httpx").setLevel(logging.WARNING)

logger = logging.getLogger("embedding-worker")

CONCURRENT_WORKERS = int(os.environ.get("CONCURRENT_WORKERS", "16"))
VISIBILITY_TIMEOUT = int(os.environ.get("VISIBILITY_TIMEOUT", "600"))
POLL_INTERVAL = float(os.environ.get("POLL_INTERVAL", "0.5"))
RATE_LIMIT_ENABLED = os.environ.get("RATE_LIMIT_ENABLED", "true").lower() != "false"
MAX_IN_FLIGHT = max(1, int(os.environ.get("MAX_IN_FLIGHT", str(CONCURRENT_WORKERS))))
RECEIVE_BATCH_LIMIT = 32
_DEFAULT_RENEW_INTERVAL = max(15.0, min(120.0, VISIBILITY_TIMEOUT * 0.5))
VISIBILITY_RENEW_INTERVAL = float(
    os.environ.get("VISIBILITY_RENEW_INTERVAL", str(_DEFAULT_RENEW_INTERVAL))
)

STEP_ID = "embedding"
DEFAULT_CHUNK_TYPES = {"CLAUSE", "BODY"}


def process_message(embedding_client, row_key: str, step_id: str, limiter=None) -> None:
    """Process a single embedding task."""
    mark_step_started(row_key, step_id)
    with tracked_processing(step_id, row_key) as tracker:
        logger.info("Processing row_key=%s step_id=%s", row_key, step_id)

        with sentry_sdk.start_span(op="db.query", name="Load step config"):
            config = load_step_config(row_key, step_id)

        with sentry_sdk.start_span(op="db.query", name="Load chunks"):
            chunks_data = sql_client.load_chunks(row_key)

        if chunks_data is None:
            sql_client.set_embedding_error(row_key, "No chunking run found for row_key", step_id)
            return

        chunks = chunks_data.get("chunks", [])
        if not chunks:
            sql_client.set_embedding_error(row_key, "Chunks list is empty", step_id)
            return

        # Extract chunk_types filter from config
        # Default to substantive chunks only.
        chunk_types = set(DEFAULT_CHUNK_TYPES)
        if config and "chunk_types" in config:
            raw = config["chunk_types"]
            if isinstance(raw, list) and raw:
                chunk_types = set(raw)

        tracker.record("input_chunks", len(chunks))

        with sentry_sdk.start_span(op="api.embed", name="Generate embeddings") as span:
            if config:
                span.set_data("embedding.model", config.get("model", "default"))
            output = embed_chunks(embedding_client, chunks_data, chunk_types=chunk_types, limiter=limiter)

        embedded = output.get("embedded_chunks", 0)
        total = output.get("total_chunks", 0)
        truncated = output.get("truncated_chunks", 0)
        tracker.record("chunks_embedded", embedded)
        tracker.record("chunks_skipped", total - embedded)
        tracker.record("chunks_truncated", truncated)

        with sentry_sdk.start_span(op="db.write", name="Save embeddings"):
            sql_client.save_embeddings(row_key, output, step_id)

        if truncated:
            logger.warning(
                "Embedded row_key=%s, %d/%d chunks (%d truncated), %.1fs",
                row_key,
                embedded,
                total,
                truncated,
                tracker.elapsed,
            )
        else:
            logger.info(
                "Embedded row_key=%s, %d/%d chunks, %.1fs",
                row_key,
                embedded,
                total,
                tracker.elapsed,
            )


def main() -> None:
    """Main worker loop: poll queue, process messages with thread pool."""
    running = True
    metrics = WorkerMetrics("embedding-worker", STEP_ID)

    def handle_signal(sig: int, frame) -> None:
        nonlocal running
        logger.info("Received signal %d, shutting down gracefully...", sig)
        running = False
        metrics.stop_resource_collector()
        sentry_sdk.flush(timeout=2.0)

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    queue = EmbeddingQueueClient()
    embedding_client = create_embedding_client()
    limiter = AdaptiveRateLimiter(enabled=RATE_LIMIT_ENABLED)
    metrics.start_resource_collector()

    logger.info(
        "Embedding worker started (workers=%d, visibility_timeout=%ds)",
        CONCURRENT_WORKERS,
        VISIBILITY_TIMEOUT,
    )
    start_health_probe()

    with concurrent.futures.ThreadPoolExecutor(max_workers=CONCURRENT_WORKERS) as pool:
        def submit_task(message):
            row_key, step_id = parse_message(message.content, STEP_ID)
            future = pool.submit(
                process_message,
                embedding_client,
                row_key,
                step_id,
                limiter,
            )
            return future, row_key, step_id

        def on_success(task: QueueTask) -> None:
            queue.delete_message(task.message)
            metrics.on_success()

        def on_transient_error(task: QueueTask, exc: Exception) -> None:
            metrics.on_transient_error()
            logger.warning(
                "Transient error for row_key=%s, will retry via queue: %s",
                task.row_key,
                exc,
            )

        def on_permanent_error(task: QueueTask, exc: Exception) -> None:
            metrics.on_permanent_error()
            sentry_sdk.capture_exception(exc)
            sentry_sdk.flush(timeout=5.0)
            logger.error(
                "Permanent failure for row_key=%s",
                task.row_key,
                exc_info=exc,
            )
            sql_client.set_embedding_error(task.row_key, str(exc), task.step_id)
            queue.delete_message(task.message)

        run_worker_loop(
            is_running=lambda: running,
            queue=queue,
            submit_task=submit_task,
            on_success=on_success,
            on_transient_error=on_transient_error,
            on_permanent_error=on_permanent_error,
            transient_exceptions=TRANSIENT_ERRORS,
            max_in_flight=MAX_IN_FLIGHT,
            visibility_timeout=VISIBILITY_TIMEOUT,
            poll_interval=POLL_INTERVAL,
            receive_batch_limit=RECEIVE_BATCH_LIMIT,
            visibility_renew_interval=VISIBILITY_RENEW_INTERVAL,
            logger=logger,
        )


if __name__ == "__main__":
    main()
