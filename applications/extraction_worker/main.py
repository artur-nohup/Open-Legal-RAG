"""Extraction worker -- polls Azure Storage Queue for row_keys,
downloads blobs, sends them through the Tika sidecar, and writes
extracted text back to SQL.
"""

import concurrent.futures
import logging
import os
import signal
from urllib.parse import urlparse

import sentry_sdk
from azure.core.exceptions import ResourceNotFoundError
from azure.identity import DefaultAzureCredential
from azure.storage.blob import BlobServiceClient
import httpx

from extractor import extract_text, wait_for_tika
from queue_client import ExtractionQueueClient
from pipeline_common import parse_message, mark_step_started, set_blob_missing
from pipeline_worker import tracked_processing, WorkerMetrics
from queue_worker import QueueTask, run_worker_loop
from health_probe import start_health_probe
from sentry_config import init_sentry
from sql_client import lookup_document, save_extraction, set_extraction_error

TRANSIENT_ERRORS = (ConnectionError, TimeoutError, httpx.ConnectError, httpx.TimeoutException, OSError)

init_sentry("extraction-worker")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logging.getLogger("azure").setLevel(logging.WARNING)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger("extraction-worker")

CONCURRENT_WORKERS = int(os.environ.get("CONCURRENT_WORKERS", "4"))
VISIBILITY_TIMEOUT = int(os.environ.get("VISIBILITY_TIMEOUT", "300"))
POLL_INTERVAL = float(os.environ.get("POLL_INTERVAL", "0.5"))
MAX_IN_FLIGHT = max(1, int(os.environ.get("MAX_IN_FLIGHT", str(CONCURRENT_WORKERS))))
RECEIVE_BATCH_LIMIT = 32
_DEFAULT_RENEW_INTERVAL = max(15.0, min(120.0, VISIBILITY_TIMEOUT * 0.5))
VISIBILITY_RENEW_INTERVAL = float(
    os.environ.get("VISIBILITY_RENEW_INTERVAL", str(_DEFAULT_RENEW_INTERVAL))
)
EXTRACTOR_VERSION = os.environ.get(
    "EXTRACTOR_VERSION", "data-extraction-service:0.3.6"
)

STEP_ID = "extraction"


def create_blob_service() -> BlobServiceClient:
    """Create a BlobServiceClient using managed identity."""
    storage_account = os.environ.get("BLOB_STORAGE_ACCOUNT_NAME", "REDACTED")
    return BlobServiceClient(
        account_url=f"https://{storage_account}.blob.core.windows.net",
        credential=DefaultAzureCredential(),
        max_single_get_size=64 * 1024 * 1024,   # 64 MB single-shot download
        max_chunk_get_size=8 * 1024 * 1024,       # 8 MB chunks for large blobs
    )


def process_message(row_key: str, step_id: str, blob_service: BlobServiceClient) -> None:
    """Process a single extraction task: download blob -> Tika -> SQL."""
    mark_step_started(row_key, step_id)
    with tracked_processing(step_id, row_key) as tracker:
        logger.info("Processing row_key=%s step_id=%s", row_key, step_id)

        with sentry_sdk.start_span(op="db.query", name="Lookup document metadata"):
            doc = lookup_document(row_key)

        if doc is None:
            logger.warning("No document found for row_key=%s, skipping", row_key)
            return

        blob_url = doc["blob_url"]
        if not blob_url:
            logger.warning("No blob_url for row_key=%s, skipping", row_key)
            set_extraction_error(row_key, "NO_BLOB_URL", step_id)
            return

        # Parse container and blob path from blob_url
        parsed = urlparse(blob_url)
        path_parts = parsed.path.lstrip("/").split("/", 1)
        if len(path_parts) < 2:
            logger.error("Cannot parse container/blob from blob_url=%s", blob_url[:120])
            set_extraction_error(row_key, "INVALID_BLOB_URL", step_id)
            return

        container_name, blob_path = path_parts
        blob_client = blob_service.get_blob_client(container_name, blob_path)

        with sentry_sdk.start_span(op="blob.download", name="Download blob") as span:
            logger.debug("Downloading blob: %s/%s", container_name, blob_path[:80])
            blob_bytes = blob_client.download_blob().readall()
            blob_size = len(blob_bytes)
            span.set_data("blob.size_bytes", blob_size)
            tracker.record("blob_size", blob_size, unit="byte")

        with sentry_sdk.start_span(op="tika.extract", name="Extract text via Tika") as span:
            span.set_data("blob.size_bytes", blob_size)
            text, meta = extract_text(blob_bytes)
            chars = len(text) if text else 0
            span.set_data("extracted.chars", chars)

        del blob_bytes  # free memory before SQL write

        with sentry_sdk.start_span(op="db.write", name="Save extraction to SQL"):
            save_extraction(
                row_key=row_key,
                text=text,
                meta=meta,
                version=EXTRACTOR_VERSION,
                step_id=step_id,
            )

        tracker.record("chars", chars)
        logger.info("Extracted row_key=%s, %d chars, %.1fs", row_key, chars, tracker.elapsed)


def main() -> None:
    """Main worker loop: poll queue, process messages with thread pool."""
    running = True
    metrics = WorkerMetrics("extraction-worker", STEP_ID)

    def handle_signal(sig: int, frame) -> None:
        nonlocal running
        logger.info("Received signal %d, shutting down gracefully...", sig)
        running = False
        metrics.stop_resource_collector()
        sentry_sdk.flush(timeout=2.0)

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    queue = ExtractionQueueClient()
    blob_service = create_blob_service()

    metrics.start_resource_collector()

    logger.info("Waiting for Tika sidecar to be ready...")
    wait_for_tika()

    logger.info(
        "Extraction worker started (workers=%d, visibility_timeout=%ds)",
        CONCURRENT_WORKERS,
        VISIBILITY_TIMEOUT,
    )
    logger.info("Queue: %s", os.environ.get("QUEUE_NAME", "extraction-tasks"))
    start_health_probe()

    with concurrent.futures.ThreadPoolExecutor(max_workers=CONCURRENT_WORKERS) as pool:
        def submit_task(message):
            row_key, step_id = parse_message(message.content, STEP_ID)
            future = pool.submit(process_message, row_key, step_id, blob_service)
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

            if isinstance(exc, ResourceNotFoundError):
                sentry_sdk.metrics.count(
                    "extraction.blob_not_found",
                    1,
                    attributes=metrics._tags,
                )
                logger.warning(
                    "Blob not found for row_key=%s — marking as permanently failed",
                    task.row_key,
                )
                set_blob_missing(task.row_key)
                set_extraction_error(task.row_key, "BLOB_NOT_FOUND", task.step_id)
            elif (
                isinstance(exc, httpx.HTTPStatusError)
                and exc.response is not None
                and exc.response.status_code == 422
            ):
                sentry_sdk.metrics.count(
                    "extraction.unsupported_format",
                    1,
                    attributes=metrics._tags,
                )
                logger.warning(
                    "Tika 422 for row_key=%s — unsupported file format",
                    task.row_key,
                )
                set_extraction_error(task.row_key, "UNSUPPORTED_FORMAT", task.step_id)
            else:
                sentry_sdk.capture_exception(exc)
                sentry_sdk.flush(timeout=5.0)
                logger.error(
                    "Permanent failure for row_key=%s",
                    task.row_key,
                    exc_info=exc,
                )
                set_extraction_error(task.row_key, str(exc), task.step_id)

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
