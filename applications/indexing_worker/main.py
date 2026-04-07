"""Indexing worker -- polls Azure Storage Queue for row_keys,
loads chunks + embeddings + metadata from SQL, builds ES documents,
and bulk-indexes them into Elasticsearch.

Designed for single-instance, moderate-concurrency operation.  Multiple
threads process documents in parallel while KEDA scales to 0 when the
queue is empty and to 1 when work arrives.
"""

import concurrent.futures
import logging
import os
import signal

import elasticsearch
import sentry_sdk
from indexing_worker.queue_client import IndexingQueueClient
from indexing_worker import sql_client
from indexing_worker.indexer import (
    create_es_client,
    ensure_index_mapping,
    build_es_documents,
    bulk_index,
    delete_documents,
)
from pipeline_common import parse_message, load_step_config, mark_step_started
from pipeline_worker import tracked_processing, WorkerMetrics
from queue_worker import QueueTask, run_worker_loop
from health_probe import start_health_probe
from sentry_config import init_sentry

init_sentry("indexing-worker")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logging.getLogger("azure").setLevel(logging.WARNING)
logging.getLogger("elastic_transport").setLevel(logging.WARNING)
logging.getLogger("httpx").setLevel(logging.WARNING)

logger = logging.getLogger("indexing-worker")

CONCURRENT_WORKERS = int(os.environ.get("CONCURRENT_WORKERS", "4"))
VISIBILITY_TIMEOUT = int(os.environ.get("VISIBILITY_TIMEOUT", "300"))
POLL_INTERVAL = float(os.environ.get("POLL_INTERVAL", "0.5"))
MAX_IN_FLIGHT = max(1, int(os.environ.get("MAX_IN_FLIGHT", str(CONCURRENT_WORKERS))))
RECEIVE_BATCH_LIMIT = 32
_DEFAULT_RENEW_INTERVAL = max(15.0, min(120.0, VISIBILITY_TIMEOUT * 0.5))
VISIBILITY_RENEW_INTERVAL = float(
    os.environ.get("VISIBILITY_RENEW_INTERVAL", str(_DEFAULT_RENEW_INTERVAL))
)

STEP_ID = "indexing"

TRANSIENT_ERRORS = (elasticsearch.ConnectionError, elasticsearch.ConnectionTimeout)


def process_message(es_client, row_key: str, step_id: str) -> None:
    """Process a single indexing task."""
    mark_step_started(row_key, step_id)
    with tracked_processing(step_id, row_key) as tracker:
        logger.info("Processing row_key=%s step_id=%s", row_key, step_id)

        with sentry_sdk.start_span(op="db.query", name="Load step config"):
            config = load_step_config(row_key, step_id)

        if config is None:
            sql_client.set_error(row_key, "No step config found in document_step_state", step_id)
            return

        index_name = config.get("index_name")
        if not index_name:
            sql_client.set_error(row_key, "No index_name in step config", step_id)
            return

        # Load all indexing data in a single DB connection
        with sentry_sdk.start_span(op="db.query", name="Load all indexing data"):
            data = sql_client.load_all_indexing_data(row_key, config)

        search_exclusions = data.get("search_exclusions") or {}
        document_excluded = bool(search_exclusions.get("document_excluded"))
        excluded_chunk_indices = {
            int(value) for value in search_exclusions.get("excluded_chunk_indices", [])
        }

        if document_excluded:
            with sentry_sdk.start_span(op="es.delete", name="Delete excluded document"):
                delete_stats = delete_documents(es_client, index_name, row_key)

            if delete_stats["errors"] > 0:
                raise RuntimeError(
                    f"Failed to delete excluded document from search: {delete_stats['error_details']}"
                )

            output = {
                "index_name": index_name,
                "documents_indexed": 0,
                "errors": 0,
                "total_chunks": 0,
                "documents_built": 0,
                "error_details": "Document excluded from search",
            }
            with sentry_sdk.start_span(op="db.write", name="Save indexing results"):
                sql_client.save_results(row_key, output, step_id)
            return

        chunks_data = data["chunks"]
        if chunks_data is None:
            sql_client.set_error(row_key, "No chunks found", step_id)
            return

        chunks = chunks_data.get("chunks", [])
        if not chunks:
            sql_client.set_error(row_key, "Chunks list is empty", step_id)
            return

        embedding_data = data["embeddings"]
        if embedding_data is None:
            sql_client.set_error(row_key, "No embedding output found", step_id)
            return

        embeddings = embedding_data.get("embeddings", {})
        if not embeddings:
            logger.info(
                "No embeddings available for row_key=%s (likely filtered by chunk_types); marking indexing done with 0 documents",
                row_key,
            )
            output = {
                "index_name": index_name,
                "documents_indexed": 0,
                "errors": 0,
                "total_chunks": len(chunks),
                "documents_built": 0,
                "error_details": "No embeddings available for configured chunk_types",
            }
            with sentry_sdk.start_span(op="db.write", name="Save indexing results"):
                sql_client.save_results(row_key, output, step_id)
            return

        embedding_dims = embedding_data.get("dims")
        if not isinstance(embedding_dims, int) or embedding_dims <= 0:
            sql_client.set_error(row_key, f"Invalid embedding dimensions: {embedding_dims!r}", step_id)
            return

        # Ensure ES vector mapping dims always match the embedding model output.
        mapping_config = dict(config)
        mapping_config["embedding_dims"] = embedding_dims

        metadata = data["metadata"]
        field_extraction = data["field_extraction"]

        with sentry_sdk.start_span(op="es.mapping", name="Ensure index mapping"):
            ensure_index_mapping(es_client, index_name, mapping_config)

        with sentry_sdk.start_span(op="es.build", name="Build ES documents"):
            documents = build_es_documents(
                row_key=row_key,
                chunks_data=chunks_data,
                embedding_data=embedding_data,
                metadata=metadata,
                field_extraction=field_extraction,
                config=config,
                excluded_chunk_indices=excluded_chunk_indices,
            )

        tracker.record("documents_built", len(documents))

        if excluded_chunk_indices:
            with sentry_sdk.start_span(op="es.delete", name="Delete excluded chunks"):
                delete_stats = delete_documents(
                    es_client,
                    index_name,
                    row_key,
                    sorted(excluded_chunk_indices),
                )
            if delete_stats["errors"] > 0:
                raise RuntimeError(
                    f"Failed to delete excluded chunks from search: {delete_stats['error_details']}"
                )

        with sentry_sdk.start_span(op="es.bulk", name="Bulk index"):
            stats = bulk_index(es_client, documents)

        tracker.record("documents_indexed", stats["indexed"], tags={"index": index_name})
        tracker.record("index_errors", stats["errors"], tags={"index": index_name})

        if stats["errors"] > 0:
            logger.warning(
                "Partial indexing failure: row_key=%s, indexed=%d, errors=%d, index=%s",
                row_key, stats["indexed"], stats["errors"], index_name,
            )

        # Save results
        output = {
            "index_name": index_name,
            "documents_indexed": stats["indexed"],
            "errors": stats["errors"],
            "total_chunks": len(chunks),
            "documents_built": len(documents),
            "error_details": stats.get("error_details"),
        }
        with sentry_sdk.start_span(op="db.write", name="Save indexing results"):
            sql_client.save_results(row_key, output, step_id)

        logger.info(
            "Indexed row_key=%s, %d documents to %s (%d errors), %.1fs",
            row_key,
            stats["indexed"],
            index_name,
            stats["errors"],
            tracker.elapsed,
        )


def main() -> None:
    """Main worker loop: poll queue, process messages with thread pool."""
    running = True
    metrics = WorkerMetrics("indexing-worker", STEP_ID)

    def handle_signal(sig: int, frame) -> None:
        nonlocal running
        logger.info("Received signal %d, shutting down gracefully...", sig)
        running = False
        metrics.stop_resource_collector()
        sentry_sdk.flush(timeout=2.0)

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    queue = IndexingQueueClient()
    es_client = create_es_client()
    metrics.start_resource_collector()

    logger.info(
        "Indexing worker started (workers=%d, visibility_timeout=%ds)",
        CONCURRENT_WORKERS,
        VISIBILITY_TIMEOUT,
    )
    start_health_probe()

    with concurrent.futures.ThreadPoolExecutor(max_workers=CONCURRENT_WORKERS) as pool:
        def submit_task(message):
            row_key, step_id = parse_message(message.content, STEP_ID)
            future = pool.submit(process_message, es_client, row_key, step_id)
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
