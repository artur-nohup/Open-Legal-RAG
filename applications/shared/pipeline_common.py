"""Shared utilities for all pipeline workers.

Every worker imports from here instead of duplicating these functions.
Covers: queue message parsing, ODBC connection strings, and step config loading.
"""

import base64
import json
import logging
import os

import pyodbc

logger = logging.getLogger(__name__)


def get_odbc_connection_string() -> str:
    """Convert ADO.NET-style SQL_CONNECTION_STRING to pyodbc format."""
    ado = os.environ["SQL_CONNECTION_STRING"]
    pairs: dict[str, str] = {}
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


def parse_message(content: str, default_step_id: str) -> tuple[str, str]:
    """Parse queue message. Returns (row_key, step_id).

    Supports two formats:
      1. JSON or base64-encoded JSON with row_key and step_id fields
      2. Plain row_key string (legacy)

    Workers read their own config from document_step_state — the queue
    message is purely a routing signal.
    """
    # Try plain JSON first
    try:
        msg = json.loads(content)
        if isinstance(msg, dict) and "row_key" in msg:
            return msg["row_key"], msg.get("step_id", default_step_id)
    except (json.JSONDecodeError, KeyError, TypeError):
        pass

    # Try base64-encoded JSON
    try:
        decoded = base64.b64decode(content).decode("utf-8")
        msg = json.loads(decoded)
        if isinstance(msg, dict) and "row_key" in msg:
            return msg["row_key"], msg.get("step_id", default_step_id)
    except Exception:
        pass

    # Fall back to treating content as a plain row_key
    return content, default_step_id


def load_step_config(row_key: str, step_id: str) -> dict | None:
    """Load step config from document_step_state.

    Returns the parsed config dict, or None if no config is set.
    Handles double-encoded JSON strings (e.g. when step_config was
    stored as a JSON string literal instead of an object).
    """
    conn_str = get_odbc_connection_string()
    with pyodbc.connect(conn_str) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT config FROM document_step_state WHERE row_key = ? AND step_id = ?",
            row_key,
            step_id,
        )
        row = cursor.fetchone()
    if row is None or row[0] is None:
        return None
    parsed = json.loads(row[0])
    # Guard against double-encoded JSON: if json.loads returned a string,
    # try parsing one more level.
    if isinstance(parsed, str):
        try:
            parsed = json.loads(parsed)
        except (json.JSONDecodeError, TypeError):
            logger.warning("step_config for row_key=%s step_id=%s is a bare string, not a JSON object", row_key, step_id)
            return None
    if not isinstance(parsed, dict):
        logger.warning("step_config for row_key=%s step_id=%s is %s, expected dict", row_key, step_id, type(parsed).__name__)
        return None
    return parsed


def set_blob_exists(row_key: str) -> None:
    """Mark a document's blob as confirmed present in storage."""
    conn_str = get_odbc_connection_string()
    with pyodbc.connect(conn_str) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE document_system_state SET blob_exists = 1 "
            "WHERE row_key = ? AND (blob_exists IS NULL OR blob_exists = 0)",
            row_key,
        )
        conn.commit()


def set_blob_missing(row_key: str) -> None:
    """Mark a document's blob as confirmed missing from storage."""
    conn_str = get_odbc_connection_string()
    with pyodbc.connect(conn_str) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE document_system_state SET blob_exists = 0 WHERE row_key = ?",
            row_key,
        )
        conn.commit()


def mark_step_started(row_key: str, step_id: str) -> None:
    """Record when a worker begins processing this step.

    Called at the top of every worker's ``process_message`` — before
    ``tracked_processing`` — so that queue-wait time
    (``started_at - queued_at``) and active processing time
    (``completed_at - started_at``) can be derived from SQL alone.
    """
    conn_str = get_odbc_connection_string()
    with pyodbc.connect(conn_str) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE document_step_state SET started_at = SYSDATETIMEOFFSET() "
            "WHERE row_key = ? AND step_id = ?",
            row_key,
            step_id,
        )
        conn.commit()
