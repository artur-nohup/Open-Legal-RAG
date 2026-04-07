"""Chunking worker -- polls Azure Storage Queue for row_keys,
loads extracted text from SQL, runs the ChunkingExecutor, and
writes chunks back to SQL.
"""

import concurrent.futures
import logging
import os
import signal

import sentry_sdk
from openai import RateLimitError, APITimeoutError, APIConnectionError, InternalServerError
from chunking_worker.queue_client import ChunkingQueueClient
from chunking_worker import sql_client
from chunking_worker.chunker import chunk_document
from pipeline_common import parse_message, load_step_config, mark_step_started
from pipeline_worker import tracked_processing, WorkerMetrics
from queue_worker import QueueTask, run_worker_loop
from rate_limiter import AdaptiveRateLimiter
from health_probe import start_health_probe
from sentry_config import init_sentry

TRANSIENT_ERRORS = (RateLimitError, APITimeoutError, APIConnectionError, InternalServerError, ConnectionError, TimeoutError)

init_sentry("chunking-worker")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logging.getLogger("azure").setLevel(logging.WARNING)
logging.getLogger("openai").setLevel(logging.INFO)
logging.getLogger("httpx").setLevel(logging.INFO)
logger = logging.getLogger("chunking-worker")

CONCURRENT_WORKERS = int(os.environ.get("CONCURRENT_WORKERS", "20"))
SERVICE_TIER = (os.environ.get("SERVICE_TIER") or "").strip().lower() or None
_DEFAULT_VISIBILITY_TIMEOUT = "1200" if SERVICE_TIER == "flex" else "600"
VISIBILITY_TIMEOUT = int(os.environ.get("VISIBILITY_TIMEOUT", _DEFAULT_VISIBILITY_TIMEOUT))
POLL_INTERVAL = float(os.environ.get("POLL_INTERVAL", "0.5"))
RATE_LIMIT_ENABLED = os.environ.get("RATE_LIMIT_ENABLED", "true").lower() != "false"
MAX_IN_FLIGHT = max(1, int(os.environ.get("MAX_IN_FLIGHT", str(CONCURRENT_WORKERS))))
RECEIVE_BATCH_LIMIT = 16
_DEFAULT_RENEW_INTERVAL = max(15.0, min(120.0, VISIBILITY_TIMEOUT * 0.5))
VISIBILITY_RENEW_INTERVAL = float(
    os.environ.get("VISIBILITY_RENEW_INTERVAL", str(_DEFAULT_RENEW_INTERVAL))
)

STEP_ID = "chunking"


def process_message(row_key: str, step_id: str, limiter=None) -> None:
    """Process a single chunking task."""
    mark_step_started(row_key, step_id)
    with tracked_processing(step_id, row_key) as tracker:
        logger.info("Processing row_key=%s step_id=%s", row_key, step_id)

        with sentry_sdk.start_span(op="db.query", name="Load step config"):
            config = load_step_config(row_key, step_id)

        with sentry_sdk.start_span(op="db.query", name="Load extracted text"):
            text = sql_client.load_extracted_text(row_key)

        if text is None:
            sql_client.set_chunking_error(row_key, "No extracted text found in extraction_outputs", step_id)
            return

        if not text.strip():
            sql_client.set_chunking_error(row_key, "Extracted text is empty", step_id)
            return

        tracker.record("input_chars", len(text))

        with sentry_sdk.start_span(op="gen_ai.invoke_agent", name="invoke_agent Chunking Agent") as agent_span:
            agent_span.set_data("gen_ai.agent.name", "Chunking Agent")
            agent_span.set_data("gen_ai.request.model", os.environ.get("MODEL_NAME", "gpt-5.4-mini"))
            output = chunk_document(text, limiter=limiter, config=config, doc_id=row_key)

        chunk_count = output.get("chunk_count", 0)
        tracker.record("chunks", chunk_count)

        chunk_types = set()
        for ch in output.get("chunks", []):
            ct = ch.get("chunk_type")
            if ct:
                chunk_types.add(ct)
        if chunk_types:
            tracker.record("chunk_types", len(chunk_types))

        with sentry_sdk.start_span(op="db.write", name="Save chunks"):
            sql_client.save_chunks(row_key, output, step_id)

        logger.info(
            "Chunked row_key=%s, %d chunks, %.1fs",
            row_key,
            chunk_count,
            tracker.elapsed,
        )


def main() -> None:
    """Main worker loop: poll queue, process messages with thread pool."""
    running = True
    metrics = WorkerMetrics("chunking-worker", STEP_ID)

    def handle_signal(sig: int, frame) -> None:
        nonlocal running
        logger.info("Received signal %d, shutting down gracefully...", sig)
        running = False
        metrics.stop_resource_collector()
        sentry_sdk.flush(timeout=2.0)

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    queue = ChunkingQueueClient()
    limiter = AdaptiveRateLimiter(enabled=RATE_LIMIT_ENABLED)
    metrics.start_resource_collector()

    logger.info(
        "Chunking worker started (workers=%d, visibility_timeout=%ds, service_tier=%s)",
        CONCURRENT_WORKERS,
        VISIBILITY_TIMEOUT,
        SERVICE_TIER or "default",
    )
    start_health_probe()

    with concurrent.futures.ThreadPoolExecutor(max_workers=CONCURRENT_WORKERS) as pool:
        def submit_task(message):
            row_key, step_id = parse_message(message.content, STEP_ID)
            future = pool.submit(process_message, row_key, step_id, limiter)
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
                exc_info=exc,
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
            sql_client.set_chunking_error(task.row_key, str(exc), task.step_id)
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
