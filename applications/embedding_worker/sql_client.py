"""SQL client for the embedding pipeline."""

import json
import logging
import struct

import pyodbc
from pipeline_common import get_odbc_connection_string

logger = logging.getLogger(__name__)

STEP_ID = "embedding"


def load_chunks(row_key: str) -> dict | None:
    """Load chunking run metadata and chunk rows from the typed tables."""
    conn_str = get_odbc_connection_string()
    with pyodbc.connect(conn_str) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT chunk_count, chunking_mode, template FROM chunking_runs WHERE row_key = ?",
            row_key,
        )
        run_row = cursor.fetchone()
        if run_row is None:
            return None
        cursor.execute(
            "SELECT chunk_index, content, chunk_type, hierarchy_path, depth, "
            "start_line, end_line, rule_type, pattern_used "
            "FROM chunking_outputs WHERE row_key = ? ORDER BY chunk_index",
            row_key,
        )
        chunk_rows = cursor.fetchall()

    chunks = []
    for r in chunk_rows:
        chunks.append({
            "chunk_index": r[0], "content": r[1], "chunk_type": r[2],
            "hierarchy_path": r[3], "depth": r[4], "start_line": r[5],
            "end_line": r[6], "rule_type": r[7], "pattern_used": r[8],
        })
    template = json.loads(run_row[2]) if run_row[2] else None
    return {
        "chunks": chunks,
        "chunk_count": run_row[0],
        "chunking_mode": run_row[1],
        "template": template,
    }


def save_embeddings(row_key: str, output: dict, step_id: str = STEP_ID) -> None:
    """Write embedding results to typed tables and mark step as done (single transaction)."""
    model = output["model"]
    dims = output["dims"]
    total_chunks = output["total_chunks"]
    embedded_chunks = output["embedded_chunks"]
    embed_chunk_types = output.get("embed_chunk_types")
    embeddings = output.get("embeddings", {})

    embed_chunk_types_json = json.dumps(embed_chunk_types) if embed_chunk_types is not None else None

    conn_str = get_odbc_connection_string()
    with pyodbc.connect(conn_str, autocommit=False) as conn:
        cursor = conn.cursor()

        # Upsert embedding run metadata
        cursor.execute("""
            MERGE embedding_runs AS target
            USING (SELECT ? AS row_key) AS source
                ON target.row_key = source.row_key
            WHEN MATCHED THEN UPDATE SET
                model = ?, dims = ?, total_chunks = ?, embedded_chunks = ?,
                embed_chunk_types = ?, completed_at = SYSDATETIMEOFFSET()
            WHEN NOT MATCHED THEN INSERT
                (row_key, model, dims, total_chunks, embedded_chunks, embed_chunk_types)
                VALUES (?, ?, ?, ?, ?, ?);
        """, row_key,
            model, dims, total_chunks, embedded_chunks, embed_chunk_types_json,
            row_key, model, dims, total_chunks, embedded_chunks, embed_chunk_types_json)

        # Replace embedding vectors
        cursor.execute("DELETE FROM embedding_outputs WHERE row_key = ?", row_key)

        for chunk_index_str, vector in embeddings.items():
            vector_bytes = struct.pack(f"{len(vector)}f", *vector)
            cursor.execute(
                "INSERT INTO embedding_outputs (row_key, chunk_index, vector) VALUES (?, ?, ?)",
                row_key, int(chunk_index_str), vector_bytes,
            )

        # Mark step as done
        cursor.execute(
            "UPDATE document_step_state SET is_done = 1, error = NULL, completed_at = SYSDATETIMEOFFSET() "
            "WHERE row_key = ? AND step_id = ?",
            row_key,
            step_id,
        )

        conn.commit()


def set_embedding_error(row_key: str, error: str, step_id: str = STEP_ID) -> None:
    """Record embedding failure on document_step_state."""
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
