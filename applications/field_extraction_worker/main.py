"""Field extraction worker -- polls Azure Storage Queue for row_keys,
loads extracted text from SQL, runs LLM-based field extraction,
and writes results back to SQL.

Designed for single-instance operation.  A small thread pool processes
documents in parallel.  KEDA scales to 0 when the queue is empty and
to 1 when work arrives.
"""

import concurrent.futures
import logging
import os
import signal

import sentry_sdk
from field_extraction_worker.queue_client import FieldExtractionQueueClient
from field_extraction_worker import sql_client
from field_extraction_worker.extractor import create_llm_client, extract_fields, TRANSIENT_ERRORS, LLM_MODEL
from pipeline_common import parse_message, load_step_config, mark_step_started
from pipeline_worker import tracked_processing, WorkerMetrics
from queue_worker import QueueTask, run_worker_loop
from rate_limiter import AdaptiveRateLimiter
from health_probe import start_health_probe
from sentry_config import init_sentry

init_sentry("field-extraction-worker")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logging.getLogger("azure").setLevel(logging.WARNING)
logging.getLogger("openai").setLevel(logging.WARNING)
logging.getLogger("httpx").setLevel(logging.WARNING)

logger = logging.getLogger("field-extraction-worker")

CONCURRENT_WORKERS = int(os.environ.get("CONCURRENT_WORKERS", "2"))
VISIBILITY_TIMEOUT = int(os.environ.get("VISIBILITY_TIMEOUT", "600"))
POLL_INTERVAL = float(os.environ.get("POLL_INTERVAL", "0.5"))
RATE_LIMIT_ENABLED = os.environ.get("RATE_LIMIT_ENABLED", "true").lower() != "false"
MAX_IN_FLIGHT = max(1, int(os.environ.get("MAX_IN_FLIGHT", str(CONCURRENT_WORKERS))))
RECEIVE_BATCH_LIMIT = 32
_DEFAULT_RENEW_INTERVAL = max(15.0, min(120.0, VISIBILITY_TIMEOUT * 0.5))
VISIBILITY_RENEW_INTERVAL = float(
    os.environ.get("VISIBILITY_RENEW_INTERVAL", str(_DEFAULT_RENEW_INTERVAL))
)

STEP_ID = "field_extraction"


def process_message(llm_client, row_key: str, step_id: str, limiter=None) -> None:
    """Process a single field extraction task."""
    mark_step_started(row_key, step_id)
    with tracked_processing(step_id, row_key) as tracker:
        logger.info("Processing row_key=%s step_id=%s", row_key, step_id)

        with sentry_sdk.start_span(op="db.query", name="Load step config"):
            config = load_step_config(row_key, step_id)

        with sentry_sdk.start_span(op="db.query", name="Load extracted text"):
            extracted_text = sql_client.load_extracted_text(row_key)

        if extracted_text is None:
            sql_client.set_field_extraction_error(row_key, "No extraction data found", step_id)
            return

        if not extracted_text:
            sql_client.set_field_extraction_error(row_key, "Extracted text is empty", step_id)
            return

        if not config:
            sql_client.set_field_extraction_error(row_key, "No field extraction config in document_step_state", step_id)
            return

        tracker.record("input_chars", len(extracted_text))

        with sentry_sdk.start_span(op="gen_ai.invoke_agent", name="invoke_agent Field Extraction") as agent_span:
            agent_span.set_data("gen_ai.agent.name", "Field Extraction")
            agent_span.set_data("gen_ai.request.model", LLM_MODEL)
            output = extract_fields(llm_client, extracted_text, config, limiter=limiter)
            agent_span.set_data("gen_ai.usage.input_tokens", output.get("prompt_tokens", 0))
            agent_span.set_data("gen_ai.usage.output_tokens", output.get("completion_tokens", 0))

        with sentry_sdk.start_span(op="db.write", name="Save field extraction"):
            sql_client.save_field_extraction(
                row_key,
                output,
                output["stopped"],
                step_id,
            )

        tracker.record("fields_extracted", len(output.get("fields", {})))
        tracker.count("stopped" if output["stopped"] else "passed")

        if output["stopped"]:
            logger.warning("Document stopped by field extraction: row_key=%s, reason=%s", row_key, output.get("stop_reason", "unknown"))

        logger.info(
            "Extracted fields row_key=%s, stopped=%s, %.1fs",
            row_key,
            output["stopped"],
            tracker.elapsed,
        )


def main() -> None:
    """Main worker loop: poll queue, process messages with thread pool."""
    running = True
    metrics = WorkerMetrics("field-extraction-worker", STEP_ID)

    def handle_signal(sig: int, frame) -> None:
        nonlocal running
        logger.info("Received signal %d, shutting down gracefully...", sig)
        running = False
        metrics.stop_resource_collector()
        sentry_sdk.flush(timeout=2.0)

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    queue = FieldExtractionQueueClient()
    llm_client = create_llm_client()
    limiter = AdaptiveRateLimiter(enabled=RATE_LIMIT_ENABLED)
    metrics.start_resource_collector()

    logger.info(
        "Field extraction worker started (workers=%d, visibility_timeout=%ds)",
        CONCURRENT_WORKERS,
        VISIBILITY_TIMEOUT,
    )
    start_health_probe()

    with concurrent.futures.ThreadPoolExecutor(max_workers=CONCURRENT_WORKERS) as pool:
        def submit_task(message):
            row_key, step_id = parse_message(message.content, STEP_ID)
            future = pool.submit(
                process_message,
                llm_client,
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
            sql_client.set_field_extraction_error(task.row_key, str(exc), task.step_id)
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
