from __future__ import annotations

"""SQL client for the anonymisation v2 pipeline."""

import json
import logging

import pyodbc
from pipeline_common import get_odbc_connection_string

logger = logging.getLogger(__name__)

STEP_ID = "anonymisation"


def load_chunking_output(row_key: str) -> dict | None:
    """Load chunking output from chunking_outputs table."""
    conn_str = get_odbc_connection_string()
    with pyodbc.connect(conn_str) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT chunk_index, content, chunk_type "
            "FROM chunking_outputs WHERE row_key = ? ORDER BY chunk_index",
            row_key,
        )
        rows = cursor.fetchall()
    if not rows:
        return None
    chunks = [{"chunk_index": r[0], "content": r[1], "chunk_type": r[2]} for r in rows]
    return {"chunks": chunks}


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


def save_results(row_key: str, output: dict, step_id: str = STEP_ID) -> None:
    """Save anonymisation results to typed tables and mark step as done (single transaction)."""
    conn_str = get_odbc_connection_string()
    with pyodbc.connect(conn_str, autocommit=False) as conn:
        cursor = conn.cursor()

        # 1. Upsert run-level metadata into anonymisation_runs
        cursor.execute("""
            MERGE anonymisation_runs AS target
            USING (SELECT ? AS row_key) AS source
                ON target.row_key = source.row_key
            WHEN MATCHED THEN UPDATE SET
                cipher_map = ?,
                entity_summary = ?,
                total_entities_anonymised = ?,
                regex_entities_removed = ?,
                llm_entities_extracted = ?,
                processed_chunk_count = ?,
                total_chunk_count = ?,
                total_prompt_tokens = ?,
                total_completion_tokens = ?,
                overlap_chars = ?,
                model = ?,
                processing_version = ?,
                completed_at = SYSDATETIMEOFFSET()
            WHEN NOT MATCHED THEN INSERT (
                row_key, cipher_map, entity_summary,
                total_entities_anonymised, regex_entities_removed, llm_entities_extracted,
                processed_chunk_count, total_chunk_count,
                total_prompt_tokens, total_completion_tokens, overlap_chars,
                model, processing_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
            # WHEN MATCHED params
            row_key,
            json.dumps(output.get("cipher_map", {}), ensure_ascii=False),
            json.dumps(output.get("entity_summary", {}), ensure_ascii=False),
            output["total_entities_anonymised"],
            output["regex_entities_removed"],
            output["llm_entities_extracted"],
            output["processed_chunk_count"],
            output["total_chunk_count"],
            output["total_prompt_tokens"],
            output["total_completion_tokens"],
            output.get("overlap_chars"),
            output.get("model"),
            output["processing_version"],
            # WHEN NOT MATCHED params
            row_key,
            json.dumps(output.get("cipher_map", {}), ensure_ascii=False),
            json.dumps(output.get("entity_summary", {}), ensure_ascii=False),
            output["total_entities_anonymised"],
            output["regex_entities_removed"],
            output["llm_entities_extracted"],
            output["processed_chunk_count"],
            output["total_chunk_count"],
            output["total_prompt_tokens"],
            output["total_completion_tokens"],
            output.get("overlap_chars"),
            output.get("model"),
            output["processing_version"],
        )

        # 2. Replace anonymised chunk rows
        cursor.execute(
            "DELETE FROM anonymisation_outputs WHERE row_key = ?",
            row_key,
        )
        for i, chunk in enumerate(output.get("anonymised_chunks", [])):
            cursor.execute(
                "INSERT INTO anonymisation_outputs "
                "(row_key, chunk_index, content, chunk_type, chunk_index_original) "
                "VALUES (?, ?, ?, ?, ?)",
                row_key,
                i,
                chunk["content"],
                chunk.get("chunk_type"),
                chunk.get("chunk_index"),
            )

        # 3. Mark step as done
        cursor.execute(
            "UPDATE document_step_state SET is_done = 1, error = NULL, completed_at = SYSDATETIMEOFFSET() "
            "WHERE row_key = ? AND step_id = ?",
            row_key,
            step_id,
        )

        conn.commit()


def set_error(row_key: str, error: str, step_id: str = STEP_ID) -> None:
    """Record anonymisation failure on document_step_state."""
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
