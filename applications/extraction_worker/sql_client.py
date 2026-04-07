"""SQL client for the extraction pipeline.

Uses thread-local connection pooling: each worker thread keeps a single
persistent connection that is reused across documents.  Connections idle
longer than SQL_IDLE_TIMEOUT seconds are closed so the database can
auto-pause when there is no work.
"""

import json
import logging
import os
import threading
import time

import pyodbc
from pipeline_common import get_odbc_connection_string, set_blob_exists

logger = logging.getLogger(__name__)

STEP_ID = "extraction"

# Idle connections are closed after this many seconds so the database
# can auto-pause when the worker has no work.
_SQL_IDLE_TIMEOUT = int(os.environ.get("SQL_IDLE_TIMEOUT", "120"))

_local = threading.local()


def _get_connection() -> pyodbc.Connection:
    """Return a thread-local pooled connection, creating one if needed.

    Connections idle longer than _SQL_IDLE_TIMEOUT are closed and a fresh
    one is opened on next use.
    """
    entry = getattr(_local, "entry", None)

    if entry is not None:
        idle = time.monotonic() - entry["ts"]
        if idle > _SQL_IDLE_TIMEOUT:
            logger.debug("Closing idle SQL connection (%.0fs)", idle)
            try:
                entry["conn"].close()
            except Exception:
                pass
            _local.entry = None
        else:
            entry["ts"] = time.monotonic()
            return entry["conn"]

    conn = pyodbc.connect(get_odbc_connection_string(), autocommit=False)
    _local.entry = {"conn": conn, "ts": time.monotonic()}
    return conn


def _discard_connection() -> None:
    """Close and discard the current thread-local connection."""
    entry = getattr(_local, "entry", None)
    if entry is not None:
        try:
            entry["conn"].close()
        except Exception:
            pass
        _local.entry = None


def _with_retry(operation):
    """Run *operation(conn)*, retrying once on a stale connection."""
    try:
        return operation(_get_connection())
    except pyodbc.OperationalError:
        logger.debug("SQL connection stale, reconnecting")
        _discard_connection()
        return operation(_get_connection())


def lookup_document(row_key: str) -> dict | None:
    """Look up blob_url and extension for a document."""
    def _query(conn):
        cursor = conn.cursor()
        cursor.execute(
            "SELECT blob_url, extension "
            "FROM document_metadata WHERE row_key = ?",
            row_key,
        )
        row = cursor.fetchone()
        cursor.close()
        return row

    row = _with_retry(_query)
    if row is None:
        return None

    return {
        "blob_url": row[0],
        "extension": row[1],
    }


def save_extraction(
    row_key: str,
    text: str,
    meta: dict,
    version: str,
    step_id: str = STEP_ID,
) -> None:
    """Upsert extraction results and mark step as done (single transaction)."""
    content_length = len(text) if text else 0
    extraction_meta = json.dumps(meta, ensure_ascii=False) if meta else None

    def _write(conn):
        cursor = conn.cursor()

        cursor.execute("""
            MERGE extraction_outputs AS target
            USING (SELECT ? AS row_key) AS source
                ON target.row_key = source.row_key
            WHEN MATCHED THEN UPDATE SET
                extracted_text = ?,
                content_length = ?,
                extractor_version = ?,
                extraction_meta = ?,
                completed_at = SYSDATETIMEOFFSET()
            WHEN NOT MATCHED THEN INSERT
                (row_key, extracted_text, content_length, extractor_version, extraction_meta)
                VALUES (?, ?, ?, ?, ?);
        """, row_key,
             text, content_length, version, extraction_meta,
             row_key, text, content_length, version, extraction_meta)

        cursor.execute(
            "UPDATE document_step_state SET is_done = 1, error = NULL, completed_at = SYSDATETIMEOFFSET() "
            "WHERE row_key = ? AND step_id = ?",
            row_key,
            step_id,
        )

        conn.commit()
        cursor.close()

    _with_retry(_write)

    # Best-effort metadata update; extraction is already committed above.
    # Do not fail the whole task if this secondary write hits a transient DB issue.
    try:
        set_blob_exists(row_key)
    except pyodbc.Error:
        logger.warning("Could not persist blob_exists=1 for row_key=%s", row_key, exc_info=True)


def set_extraction_error(row_key: str, error: str, step_id: str = STEP_ID) -> None:
    """Record extraction failure on document_step_state."""
    def _write(conn):
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE document_step_state SET error = ?, queued_at = NULL, started_at = NULL WHERE row_key = ? AND step_id = ?",
            error,
            row_key,
            step_id,
        )
        conn.commit()
        cursor.close()

    _with_retry(_write)
