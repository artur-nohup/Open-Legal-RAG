"""
Pipeline Bridge Function App -- Queue-Triggered Wakeup Signal Pattern

Architecture:
  1. SQL trigger (trg_step_state_enqueue) fires on document_step_state changes,
     inserts ready items into pipeline_queue, writes directly to the
     bridge-signal Storage Queue (no HTTP proxy, no cold start).
  2. BridgeSignalProcessor (Queue): wakes up, drains pipeline_queue in batches
     of 500 with UPDLOCK/READPAST/ROWLOCK, sends JSON messages to worker queues,
     commits each batch. Loops until the table is empty, then returns success
     and the wakeup message is deleted. If the function crashes, the message
     resurfaces after visibilityTimeout (10 min) and a fresh instance retries.
  3. DailyReconciliation (Timer): safety net at 02:30 UTC. Finds missed items,
     inserts into pipeline_queue, drops a wakeup message.

Concurrency: multiple instances may run simultaneously if multiple wakeup
messages exist. UPDLOCK + READPAST + ROWLOCK guarantees each instance
processes non-overlapping rows with zero contention.
"""

import base64
import json
import logging
import os
import time

import azure.functions as func
import pyodbc
import sentry_sdk
from azure.identity import DefaultAzureCredential
from azure.storage.queue import QueueClient

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
BATCH_SIZE = 500  # Rows per SQL batch -- well under lock escalation threshold

# Disable ODBC connection pooling so TCP connections to SQL are truly closed
# when the pyodbc connection object is closed. Without this, the ODBC driver
# keeps idle connections alive in the worker process, preventing the serverless
# SQL database from auto-pausing.
pyodbc.pooling = False

# ---------------------------------------------------------------------------
# Sentry init (inline -- Function App uses zip deploy, no shared module)
# ---------------------------------------------------------------------------


def _before_send(event, hint):
    """Drop noisy events that add cost without value."""
    exc_info = hint.get("exc_info")
    if exc_info:
        exc_type = exc_info[0]
        ignored = ("CancelledError", "GeneratorExit", "KeyboardInterrupt", "SystemExit")
        if exc_type.__name__ in ignored:
            return None
    return event


def _before_send_transaction(event, hint):
    """Drop low-value transactions to control cost."""
    transaction_name = event.get("transaction", "")
    if transaction_name in ("/health", "/healthz", "GET /health"):
        return None
    return event


_sentry_dsn = os.environ.get("SENTRY_DSN", "")
if _sentry_dsn:
    sentry_sdk.init(
        dsn=_sentry_dsn,
        environment=os.environ.get("SENTRY_ENVIRONMENT", "dev"),
        release=os.environ.get("SENTRY_RELEASE", "unknown"),
        traces_sample_rate=float(os.environ.get("SENTRY_TRACES_SAMPLE_RATE", "0")),
        enable_logs=True,
        send_default_pii=False,
        server_name="pipeline-bridge",
        before_send=_before_send,
        before_send_transaction=_before_send_transaction,
    )
    sentry_sdk.set_tag("service", "pipeline-bridge")


# ---------------------------------------------------------------------------
# App + shared state
# ---------------------------------------------------------------------------
app = func.FunctionApp()
credential = DefaultAzureCredential()

# Cache of queue_name -> QueueClient, built lazily
_queue_clients: dict[str, QueueClient] = {}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def get_odbc_connection_string() -> str:
    """Convert ADO.NET-style SqlConnectionString to pyodbc format."""
    ado = os.environ["SqlConnectionString"]
    pairs = {}
    for part in ado.split(";"):
        part = part.strip()
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        pairs[key.strip().lower()] = value.strip()

    server = pairs.get("server", pairs.get("data source", ""))
    database = pairs.get("initial catalog", pairs.get("database", ""))
    user = pairs.get("user id", pairs.get("uid", ""))
    password = pairs.get("password", pairs.get("pwd", ""))

    return (
        f"DRIVER={{ODBC Driver 18 for SQL Server}};"
        f"SERVER={server};"
        f"DATABASE={database};"
        f"UID={user};"
        f"PWD={password};"
        f"Encrypt=yes;"
        f"TrustServerCertificate=no;"
    )


def _get_queue_client(queue_name: str) -> QueueClient:
    """Get or create a cached QueueClient for a worker queue (on pipeline
    storage account, accessed via DefaultAzureCredential)."""
    if queue_name not in _queue_clients:
        account_name = os.environ["QUEUE_ACCOUNT_NAME"]
        account_url = f"https://{account_name}.queue.core.windows.net"
        _queue_clients[queue_name] = QueueClient(
            account_url=account_url,
            queue_name=queue_name,
            credential=credential,
        )
    return _queue_clients[queue_name]


def _get_signal_queue_client() -> QueueClient:
    """Get a QueueClient for the bridge-signal queue on the function's own
    storage account (connected via QueueStorageConnection)."""
    queue_name = os.environ.get("BRIDGE_SIGNAL_QUEUE", "bridge-signal")
    key = f"__signal__{queue_name}"
    if key not in _queue_clients:
        conn_str = os.environ["QueueStorageConnection"]
        _queue_clients[key] = QueueClient.from_connection_string(
            conn_str, queue_name=queue_name,
        )
    return _queue_clients[key]


def _send_wakeup(source: str) -> None:
    """Drop a wakeup message into the bridge-signal queue."""
    client = _get_signal_queue_client()
    payload = json.dumps({"source": source, "ts": time.time()})
    client.send_message(payload)
    logging.info("Sent wakeup to bridge-signal (source=%s)", source)


def _get_active_steps(conn_str: str) -> dict[str, str]:
    """Query pipeline_steps for active steps. Returns {step_id: queue_name}."""
    with pyodbc.connect(conn_str) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT step_id, queue_name FROM pipeline_steps WHERE is_active = 1"
        )
        return {row[0]: row[1] for row in cursor.fetchall()}


# ---------------------------------------------------------------------------
# Core processing loop
# ---------------------------------------------------------------------------

def _drain_pipeline_queue(source: str) -> dict[str, int]:
    """Process pipeline_queue rows in batches with incremental commits.

    Loops until no unprocessed rows remain. Each batch:
      1. SELECT TOP(500) with row-level locking (UPDLOCK, READPAST, ROWLOCK)
      2. Send messages to per-step Storage Queues
      3. UPDATE processed_at and COMMIT -- progress is saved

    Concurrent instances automatically get non-overlapping rows via READPAST.
    If all remaining rows are locked by another instance, the SELECT returns 0
    rows and this instance exits cleanly.

    Queue triggers on FC1 have unbounded execution time, so there is no
    internal timeout. The function runs until the work is done.

    Returns {step_id: count} of messages sent.
    """
    conn_str = get_odbc_connection_string()

    step_queues = _get_active_steps(conn_str)
    if not step_queues:
        logging.info("[%s] No active pipeline steps found", source)
        return {}

    total_processed = 0
    sent_counts: dict[str, int] = {}

    with pyodbc.connect(conn_str) as conn:
        conn.autocommit = False

        while True:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT TOP(?) id, row_key, step_id "
                "FROM pipeline_queue WITH (UPDLOCK, READPAST, ROWLOCK) "
                "WHERE processed_at IS NULL "
                "ORDER BY queued_at",
                BATCH_SIZE,
            )
            batch = cursor.fetchall()

            if not batch:
                # Table is empty (or all remaining rows locked by another instance)
                conn.commit()
                break

            processed_ids: list[int] = []

            for queue_id, row_key, step_id in batch:
                queue_name = step_queues.get(step_id)
                if not queue_name:
                    logging.warning(
                        "[%s] step_id=%s not in active pipeline_steps, "
                        "marking as processed (orphaned) row_key=%s",
                        source, step_id, row_key,
                    )
                    processed_ids.append(queue_id)
                    continue

                message = {"row_key": row_key, "step_id": step_id}
                encoded = base64.b64encode(json.dumps(message).encode()).decode()

                try:
                    _get_queue_client(queue_name).send_message(
                        encoded, time_to_live=172800,
                    )
                    processed_ids.append(queue_id)
                    sent_counts[step_id] = sent_counts.get(step_id, 0) + 1
                except Exception:
                    logging.exception(
                        "[%s] Failed to send to queue=%s step=%s row_key=%s",
                        source, queue_name, step_id, row_key,
                    )
                    sentry_sdk.capture_exception()
                    # Row stays unprocessed -- picked up in next batch or next invocation

            # Commit after every batch -- locks released, progress saved
            if processed_ids:
                placeholders = ",".join("?" for _ in processed_ids)
                cursor.execute(
                    f"UPDATE pipeline_queue SET processed_at = SYSDATETIMEOFFSET() "
                    f"WHERE id IN ({placeholders})",
                    *processed_ids,
                )
            conn.commit()
            total_processed += len(processed_ids)

            logging.info(
                "[%s] Batch done: %d/%d rows (total: %d)",
                source, len(processed_ids), len(batch), total_processed,
            )

            # If we fetched rows but made zero progress (all sends failed),
            # bail out to avoid infinite spin. The unprocessed rows will be
            # retried when the queue message resurfaces or on the next wakeup.
            if not processed_ids:
                logging.warning(
                    "[%s] Batch of %d rows made zero progress (all sends failed). "
                    "Breaking out -- rows will retry on next wakeup.",
                    source, len(batch),
                )
                break

    logging.info(
        "[%s] Drain complete. %d rows processed. Sent: %s",
        source, total_processed, json.dumps(sent_counts),
    )

    for step_id, count in sent_counts.items():
        sentry_sdk.metrics.count(
            "pipeline.messages_enqueued", count,
            attributes={"step": step_id, "source": source},
        )

    return sent_counts


# =============================================================================
# Function 1: Queue Trigger -- The Workhorse
# =============================================================================

@app.function_name("BridgeSignalProcessor")
@app.queue_trigger(
    arg_name="msg",
    queue_name="bridge-signal",
    connection="QueueStorageConnection",
)
def bridge_signal_processor(msg: func.QueueMessage) -> None:
    """Process all pending pipeline_queue rows in batched incremental commits.

    Triggered by a wakeup message in bridge-signal. Loops through
    pipeline_queue in batches of 500 until the table is empty, then returns
    success and the wakeup message is deleted.

    FC1 queue triggers have unbounded execution time -- no platform timeout.
    If the function crashes, the message resurfaces after visibilityTimeout
    (10 min) and a fresh instance picks up remaining unprocessed rows.
    """
    body = msg.get_body().decode("utf-8")
    logging.info(
        "BridgeSignalProcessor triggered: %s (dequeue_count=%d)",
        body, msg.dequeue_count,
    )

    sent_counts = _drain_pipeline_queue("bridge_signal")
    logging.info("BridgeSignalProcessor complete: %s", json.dumps(sent_counts))
    sentry_sdk.flush(timeout=2.0)


# =============================================================================
# Function 2: Timer Trigger -- Daily Reconciliation
# =============================================================================

@app.function_name("DailyReconciliation")
@app.timer_trigger(
    arg_name="timer",
    schedule="0 30 4 * * *",
    run_on_startup=False,
)
def daily_reconciliation(timer: func.TimerRequest) -> None:
    """Daily maintenance (04:30 Europe/Berlin, after sync-daemon reconciliation
    at 03:00): reconcile missed wake-ups and clean up old processed entries
    from the pipeline_queue.

    After inserting reconciled items, sends a wakeup to bridge-signal so the
    queue trigger picks them up -- no inline processing.
    """
    conn_str = get_odbc_connection_string()

    # --- Reconcile missed items ---
    with pyodbc.connect(conn_str) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO pipeline_queue (row_key, step_id, queued_at) "
            "SELECT dss.row_key, dss.step_id, SYSDATETIMEOFFSET() "
            "FROM document_step_state dss "
            "INNER JOIN pipeline_steps ps ON dss.step_id = ps.step_id AND ps.is_active = 1 "
            "WHERE dss.should_run = 1 "
            "  AND dss.is_done = 0 "
            "  AND dss.error IS NULL "
            "  AND dss.stopped = 0 "
            "  AND dss.queued_at IS NULL "
            "  AND NOT EXISTS ("
            "    SELECT 1 "
            "    FROM pipeline_step_dependencies dep "
            "    LEFT JOIN document_step_state dep_state "
            "        ON dep_state.row_key = dss.row_key "
            "       AND dep_state.step_id = dep.depends_on "
            "    WHERE dep.step_id = dss.step_id "
            "      AND ("
            "          (dep_state.stopped = 1) "
            "          OR (dep.is_hard = 1 AND dep_state.row_key IS NOT NULL AND dep_state.is_done = 0) "
            "          OR (dep.is_hard = 0 AND dep_state.row_key IS NOT NULL AND dep_state.should_run = 1 AND dep_state.is_done = 0)"
            "      )"
            "  ) "
            "  AND NOT EXISTS ("
            "    SELECT 1 FROM pipeline_queue pq "
            "    WHERE pq.row_key = dss.row_key "
            "      AND pq.step_id = dss.step_id "
            "      AND pq.processed_at IS NULL"
            "  )"
        )
        reconciled = cursor.rowcount
        cursor.execute(
            "UPDATE dss SET dss.queued_at = SYSDATETIMEOFFSET() "
            "FROM document_step_state dss "
            "INNER JOIN pipeline_queue pq ON dss.row_key = pq.row_key AND dss.step_id = pq.step_id "
            "WHERE pq.processed_at IS NULL AND dss.queued_at IS NULL"
        )
        conn.commit()

    if reconciled:
        logging.info(
            "Daily reconciliation inserted %d missed items into pipeline_queue",
            reconciled,
        )
        sentry_sdk.metrics.count("pipeline.reconciled", reconciled)

    # --- Send wakeup so the queue trigger processes reconciled items ---
    if reconciled > 0:
        try:
            _send_wakeup("daily_reconciliation")
        except Exception:
            logging.exception(
                "Failed to send wakeup after reconciliation -- items will be "
                "picked up on next trigger or reconciliation"
            )
            sentry_sdk.capture_exception()

    # --- Clean up old processed pipeline_queue entries ---
    with pyodbc.connect(conn_str) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM pipeline_queue "
            "WHERE processed_at IS NOT NULL "
            "AND processed_at < DATEADD(day, -7, SYSDATETIMEOFFSET())"
        )
        deleted = cursor.rowcount
        conn.commit()
    if deleted:
        logging.info(
            "Cleaned up %d processed pipeline_queue entries older than 7 days",
            deleted,
        )
        sentry_sdk.metrics.count("pipeline.queue_cleaned", deleted)

    sentry_sdk.flush(timeout=2.0)
