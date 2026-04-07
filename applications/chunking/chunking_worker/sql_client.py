"""SQL client for the chunking pipeline."""

import json
import logging

import pyodbc
from agentic_chunker.core.content_quality import has_substantive_content
from pipeline_common import get_odbc_connection_string

logger = logging.getLogger(__name__)

STEP_ID = "chunking"


def _filter_persistable_chunks(chunks: list[dict]) -> list[dict]:
    """Drop blank or punctuation-only chunks and keep chunk indices contiguous."""
    filtered: list[dict] = []
    for chunk in chunks:
        if not has_substantive_content(chunk.get("content")):
            continue
        normalized = dict(chunk)
        normalized["chunk_index"] = len(filtered)
        filtered.append(normalized)
    return filtered


def load_extracted_text(row_key: str) -> str | None:
    """Load extracted text from the extraction_outputs table."""
    conn_str = get_odbc_connection_string()
    with pyodbc.connect(conn_str) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT extracted_text FROM extraction_outputs WHERE row_key = ?",
            row_key,
        )
        row = cursor.fetchone()
    return row[0] if row else None


def save_chunks(row_key: str, output: dict, step_id: str = STEP_ID) -> None:
    """Write chunking results to typed tables and mark step as done.

    Writes to chunking_runs (run-level metadata), chunking_outputs
    (one row per chunk), and document_step_state -- all in a single
    transaction.
    """
    chunks = _filter_persistable_chunks(output.get("chunks", []))
    chunk_count = len(chunks)
    chunking_mode = output.get("chunking_mode", "unknown")
    template = output.get("template")
    template_json = json.dumps(template, ensure_ascii=False) if template is not None else None

    conn_str = get_odbc_connection_string()
    with pyodbc.connect(conn_str, autocommit=False) as conn:
        cursor = conn.cursor()

        # 1. Upsert run-level metadata
        cursor.execute("""
            MERGE chunking_runs AS target
            USING (SELECT ? AS row_key) AS source
                ON target.row_key = source.row_key
            WHEN MATCHED THEN UPDATE SET
                chunk_count   = ?,
                chunking_mode = ?,
                template      = ?,
                completed_at  = SYSDATETIMEOFFSET()
            WHEN NOT MATCHED THEN INSERT (row_key, chunk_count, chunking_mode, template)
                VALUES (?, ?, ?, ?);
        """, row_key,
             chunk_count, chunking_mode, template_json,
             row_key, chunk_count, chunking_mode, template_json)

        # 2. Replace per-chunk rows
        cursor.execute(
            "DELETE FROM chunking_outputs WHERE row_key = ?", row_key,
        )

        for ch in chunks:
            breadcrumb_json = json.dumps(
                ch.get("breadcrumb", []), ensure_ascii=False
            )
            cursor.execute("""
                INSERT INTO chunking_outputs
                    (row_key, chunk_index, content, chunk_type,
                     hierarchy_path, depth, start_line, end_line,
                     rule_type, pattern_used, breadcrumb, heading_line_count)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
                row_key,
                ch.get("chunk_index"),
                ch.get("content"),
                ch.get("chunk_type"),
                ch.get("hierarchy_path"),
                ch.get("depth"),
                ch.get("start_line"),
                ch.get("end_line"),
                ch.get("rule_type"),
                ch.get("pattern_used"),
                breadcrumb_json,
                ch.get("heading_line_count", 0),
            )

        # 3. Mark pipeline step as done
        cursor.execute(
            "UPDATE document_step_state SET is_done = 1, error = NULL, completed_at = SYSDATETIMEOFFSET() "
            "WHERE row_key = ? AND step_id = ?",
            row_key,
            step_id,
        )

        conn.commit()


def set_chunking_error(row_key: str, error: str, step_id: str = STEP_ID) -> None:
    """Record chunking failure on document_step_state."""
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
