from __future__ import annotations

"""Anonymisation worker v2 -- polls Azure Storage Queue for row_keys,
loads chunks (or raw extracted text) and runs two-pass anonymisation
(regex + LLM with cipher-based mapping), writing results back to SQL.
"""

import concurrent.futures
import logging
import os
import signal

import sentry_sdk
from azure.core.exceptions import HttpResponseError, ServiceRequestError
from openai import RateLimitError, APITimeoutError, APIConnectionError, InternalServerError

from anonymisation_worker_v2.queue_client import AnonymisationQueueClient
from anonymisation_worker_v2 import sql_client
from anonymisation_worker_v2.anonymiser import anonymise_document
from anonymisation_worker_v2.llm_client import get_llm_runtime
from pipeline_common import parse_message, load_step_config, mark_step_started
from queue_worker import QueueTask, run_worker_loop
from rate_limiter import AdaptiveRateLimiter
from health_probe import start_health_probe
from sentry_config import init_sentry

TRANSIENT_ERRORS = (
    HttpResponseError,
    ServiceRequestError,
    ConnectionError,
    TimeoutError,
    RateLimitError,
    APITimeoutError,
    APIConnectionError,
    InternalServerError,
)

init_sentry("anonymisation-worker-v2")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logging.getLogger("azure").setLevel(logging.WARNING)
logging.getLogger("openai").setLevel(logging.WARNING)
logger = logging.getLogger("anonymisation-worker-v2")

CONCURRENT_WORKERS = int(os.environ.get("CONCURRENT_WORKERS", "10"))
VISIBILITY_TIMEOUT = int(os.environ.get("VISIBILITY_TIMEOUT", "600"))
POLL_INTERVAL = float(os.environ.get("POLL_INTERVAL", "0.5"))
RATE_LIMIT_ENABLED = os.environ.get("RATE_LIMIT_ENABLED", "true").lower() != "false"
MAX_IN_FLIGHT = max(1, int(os.environ.get("MAX_IN_FLIGHT", str(CONCURRENT_WORKERS))))
RECEIVE_BATCH_LIMIT = 16
_DEFAULT_RENEW_INTERVAL = max(15.0, min(120.0, VISIBILITY_TIMEOUT * 0.5))
VISIBILITY_RENEW_INTERVAL = float(
    os.environ.get("VISIBILITY_RENEW_INTERVAL", str(_DEFAULT_RENEW_INTERVAL))
)
STEP_ID = "anonymisation"


def process_message(row_key: str, step_id: str, limiter: AdaptiveRateLimiter | None = None) -> None:
    """Process a single anonymisation task (one document, all chunks)."""
    mark_step_started(row_key, step_id)
    logger.info("Processing row_key=%s step_id=%s", row_key, step_id)

    # 1. Load step config
    config = load_step_config(row_key, step_id)
    llm_runtime = get_llm_runtime(config)
    effective_limiter = None if llm_runtime.skip_rate_limit else limiter

    # 2. Load input: prefer chunking output, fall back to raw extraction
    chunks_data = sql_client.load_chunking_output(row_key)
    if chunks_data is not None:
        chunks = chunks_data.get("chunks", [])
        if not chunks:
            sql_client.set_error(row_key, "Chunking output contains no chunks", step_id)
            return
        logger.info("Using chunking output (%d chunks) for row_key=%s", len(chunks), row_key)
    else:
        extracted_text = sql_client.load_extracted_text(row_key)
        if not extracted_text:
            sql_client.set_error(row_key, "No chunking or extraction output found", step_id)
            return
        chunks = [{"content": extracted_text, "chunk_type": "BODY", "chunk_index": 0}]
        logger.info("No chunking output, using raw extraction text for row_key=%s", row_key)

    # 3. Run two-pass anonymisation
    with sentry_sdk.start_span(op="gen_ai.invoke_agent", name="invoke_agent Anonymisation") as agent_span:
        agent_span.set_data("gen_ai.agent.name", "Anonymisation")
        agent_span.set_data("gen_ai.request.model", llm_runtime.model_name)
        output = anonymise_document(
            runtime=llm_runtime,
            chunks=chunks,
            config=config,
            limiter=effective_limiter,
        )
        agent_span.set_data("gen_ai.usage.input_tokens", output["total_prompt_tokens"])
        agent_span.set_data("gen_ai.usage.output_tokens", output["total_completion_tokens"])

    # 4. Save results
    sql_client.save_results(row_key, output, step_id)

    logger.info(
        "Anonymised row_key=%s: %d entities (%d regex, %d LLM), %d/%d chunks processed, "
        "%d prompt tokens, %d completion tokens, provider=%s, model=%s",
        row_key,
        output["total_entities_anonymised"],
        output["regex_entities_removed"],
        output["llm_entities_extracted"],
        output["processed_chunk_count"],
        output["total_chunk_count"],
        output["total_prompt_tokens"],
        output["total_completion_tokens"],
        llm_runtime.provider,
        llm_runtime.model_name,
    )


def main() -> None:
    running = True

    def handle_signal(sig: int, frame) -> None:
        nonlocal running
        logger.info("Received signal %d, shutting down gracefully...", sig)
        running = False
        sentry_sdk.flush(timeout=2.0)

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    queue = AnonymisationQueueClient()
    limiter = AdaptiveRateLimiter(enabled=RATE_LIMIT_ENABLED)
    logger.info(
        "Anonymisation worker v2 started (workers=%d, visibility_timeout=%ds, rate_limit=%s)",
        CONCURRENT_WORKERS,
        VISIBILITY_TIMEOUT,
        RATE_LIMIT_ENABLED,
    )
    start_health_probe()

    with concurrent.futures.ThreadPoolExecutor(max_workers=CONCURRENT_WORKERS) as pool:
        def submit_task(message):
            row_key, step_id = parse_message(message.content, STEP_ID)
            future = pool.submit(process_message, row_key, step_id, limiter)
            return future, row_key, step_id

        def on_success(task: QueueTask) -> None:
            queue.delete_message(task.message)

        def on_transient_error(task: QueueTask, exc: Exception) -> None:
            logger.warning(
                "Transient error for row_key=%s, will retry via queue: %s",
                task.row_key,
                exc,
            )

        def on_permanent_error(task: QueueTask, exc: Exception) -> None:
            sentry_sdk.capture_exception(exc)
            sentry_sdk.flush(timeout=5.0)
            logger.error(
                "Permanent failure for row_key=%s",
                task.row_key,
                exc_info=exc,
            )
            sql_client.set_error(task.row_key, str(exc), task.step_id)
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
