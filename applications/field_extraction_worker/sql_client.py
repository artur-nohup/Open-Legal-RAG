"""SQL client for the field extraction pipeline."""

import json
import logging

import pyodbc
from pipeline_common import get_odbc_connection_string

logger = logging.getLogger(__name__)

STEP_ID = "field_extraction"


def load_extracted_text(row_key: str) -> str | None:
    """Load extracted text from extraction_outputs."""
    conn_str = get_odbc_connection_string()
    with pyodbc.connect(conn_str) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT extracted_text FROM extraction_outputs WHERE row_key = ?",
            row_key,
        )
        row = cursor.fetchone()

    if row and row[0]:
        return row[0]
    return None


def save_field_extraction(
    row_key: str,
    output: dict,
    stopped: bool,
    step_id: str = STEP_ID,
) -> None:
    """Upsert field extraction results and mark step as done (single transaction)."""
    fields_json = json.dumps(output.get("fields", {}), ensure_ascii=False)

    conn_str = get_odbc_connection_string()
    with pyodbc.connect(conn_str, autocommit=False) as conn:
        cursor = conn.cursor()

        cursor.execute("""
            MERGE field_extraction_outputs AS target
            USING (SELECT ? AS row_key) AS source
                ON target.row_key = source.row_key
            WHEN MATCHED THEN UPDATE SET
                model = ?,
                fields = ?,
                stopped = ?,
                stop_field = ?,
                stop_value = ?,
                input_chars = ?,
                prompt_tokens = ?,
                completion_tokens = ?,
                completed_at = SYSDATETIMEOFFSET()
            WHEN NOT MATCHED THEN INSERT (
                row_key, model, fields, stopped, stop_field, stop_value,
                input_chars, prompt_tokens, completion_tokens
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
            row_key,
            output.get("model"),
            fields_json,
            1 if stopped else 0,
            output.get("stop_field"),
            output.get("stop_value"),
            output.get("input_chars"),
            output.get("prompt_tokens"),
            output.get("completion_tokens"),
            row_key,
            output.get("model"),
            fields_json,
            1 if stopped else 0,
            output.get("stop_field"),
            output.get("stop_value"),
            output.get("input_chars"),
            output.get("prompt_tokens"),
            output.get("completion_tokens"),
        )

        cursor.execute(
            "UPDATE document_step_state SET is_done = 1, stopped = ?, error = NULL, completed_at = SYSDATETIMEOFFSET() "
            "WHERE row_key = ? AND step_id = ?",
            1 if stopped else 0,
            row_key,
            step_id,
        )

        conn.commit()


def set_field_extraction_error(row_key: str, error: str, step_id: str = STEP_ID) -> None:
    """Record field extraction failure on document_step_state."""
    conn_str = get_odbc_connection_string()
    with pyodbc.connect(conn_str) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE document_step_state SET error = ?, completed_at = SYSDATETIMEOFFSET() WHERE row_key = ? AND step_id = ?",
            error,
            row_key,
            step_id,
        )
        conn.commit()
