"""SQL client for the indexing pipeline."""

import json
import logging
import re
import struct

import pyodbc
from pipeline_common import get_odbc_connection_string

# ODBC type -155 = SQL_SS_TIMESTAMPOFFSET (DATETIMEOFFSET).
# pyodbc doesn't deserialise it natively — register a converter that
# returns the ISO 8601 string representation.
_SQL_SS_TIMESTAMPOFFSET = -155


def _handle_datetimeoffset(dto_value):
    """Convert raw DATETIMEOFFSET bytes to ISO 8601 string."""
    tup = struct.unpack("<6hI2h", dto_value)
    return "{:04d}-{:02d}-{:02d}T{:02d}:{:02d}:{:02d}.{:07d}{:+03d}:{:02d}".format(
        tup[0], tup[1], tup[2],  # year, month, day
        tup[3], tup[4], tup[5],  # hour, minute, second
        tup[6],                   # fractional seconds (100ns units)
        tup[7], tup[8],           # tz offset hours, minutes
    )

logger = logging.getLogger(__name__)

STEP_ID = "indexing"

# Only allow alphanumeric + underscore for column names to prevent SQL injection
_VALID_COLUMN_RE = re.compile(r"^[A-Za-z0-9_]+$")


def load_chunks(row_key: str, prefer_anonymised: bool = True) -> dict | None:
    """Load chunks from per-step typed tables.

    If prefer_anonymised is True and anonymisation_outputs has rows for this
    row_key, those are used (with hierarchy_path mapped back from
    chunking_outputs via chunk_index_original). Otherwise loads directly
    from chunking_outputs.

    Returns {"chunks": [list of chunk dicts]} compatible with build_es_documents.
    """
    conn_str = get_odbc_connection_string()
    with pyodbc.connect(conn_str) as conn:
        cursor = conn.cursor()

        if prefer_anonymised:
            cursor.execute(
                "SELECT COUNT(*) FROM anonymisation_outputs WHERE row_key = ?",
                row_key,
            )
            anon_count = cursor.fetchone()[0]

            if anon_count > 0:
                # Load anonymised chunks with hierarchy_path, breadcrumb, heading_line_count from chunking_outputs
                cursor.execute("""
                    SELECT a.chunk_index, a.content, a.chunk_type,
                           a.chunk_index_original, c.hierarchy_path,
                           c.breadcrumb, c.heading_line_count
                    FROM anonymisation_outputs a
                    LEFT JOIN chunking_outputs c
                        ON c.row_key = a.row_key
                        AND c.chunk_index = a.chunk_index_original
                    WHERE a.row_key = ?
                    ORDER BY a.chunk_index
                """, row_key)
                rows = cursor.fetchall()
                if not rows:
                    return None
                chunks = []
                for r in rows:
                    chunk = {
                        "chunk_index": r[0],
                        "content": r[1],
                        "chunk_type": r[2],
                        "hierarchy_path": r[4] or "",
                        "breadcrumb": r[5],
                        "heading_line_count": r[6] or 0,
                    }
                    chunks.append(chunk)
                return {"chunks": chunks}

        # Load from chunking_outputs
        cursor.execute("""
            SELECT chunk_index, content, chunk_type, hierarchy_path,
                   depth, start_line, end_line, rule_type, pattern_used,
                   breadcrumb, heading_line_count
            FROM chunking_outputs
            WHERE row_key = ?
            ORDER BY chunk_index
        """, row_key)
        rows = cursor.fetchall()
        if not rows:
            return None
        chunks = []
        for r in rows:
            chunk = {
                "chunk_index": r[0],
                "content": r[1],
                "chunk_type": r[2],
                "hierarchy_path": r[3] or "",
                "depth": r[4],
                "start_line": r[5],
                "end_line": r[6],
                "rule_type": r[7],
                "pattern_used": r[8],
                "breadcrumb": r[9],
                "heading_line_count": r[10] or 0,
            }
            chunks.append(chunk)
        return {"chunks": chunks}


def load_embeddings(row_key: str) -> dict | None:
    """Load embedding run metadata and vectors from per-step typed tables.

    Deserialises VARBINARY vectors into Python float lists using struct.
    Returns {"embeddings": {str(chunk_index): [floats]}, "model": str, "dims": int}.
    """
    conn_str = get_odbc_connection_string()
    with pyodbc.connect(conn_str) as conn:
        cursor = conn.cursor()

        cursor.execute(
            "SELECT model, dims FROM embedding_runs WHERE row_key = ?",
            row_key,
        )
        run_row = cursor.fetchone()
        if run_row is None:
            return None

        model = run_row[0]
        dims = run_row[1]

        cursor.execute(
            "SELECT chunk_index, vector FROM embedding_outputs WHERE row_key = ? ORDER BY chunk_index",
            row_key,
        )
        embed_rows = cursor.fetchall()

        embeddings = {}
        for r in embed_rows:
            chunk_index = r[0]
            binary_vector = bytes(r[1])
            floats = list(struct.unpack(f"{dims}f", binary_vector))
            embeddings[str(chunk_index)] = floats

        # Returning an empty embeddings map is valid when embedding chunk filters
        # produced no eligible chunks for this document.
        return {"embeddings": embeddings, "model": model, "dims": dims}


def load_field_extraction(row_key: str) -> dict | None:
    """Load field extraction output from per-step typed table.

    Parses the JSON fields column and returns the full row as a dict.
    """
    conn_str = get_odbc_connection_string()
    with pyodbc.connect(conn_str) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT model, fields, stopped, stop_field, stop_value, "
            "input_chars, prompt_tokens, completion_tokens "
            "FROM field_extraction_outputs WHERE row_key = ?",
            row_key,
        )
        row = cursor.fetchone()
    if row is None:
        return None
    return {
        "model": row[0],
        "fields": json.loads(row[1]),
        "stopped": bool(row[2]),
        "stop_field": row[3],
        "stop_value": row[4],
        "input_chars": row[5],
        "prompt_tokens": row[6],
        "completion_tokens": row[7],
    }


def load_document_metadata(row_key: str, fields: list[str]) -> dict:
    """Load specific columns from document_metadata.

    Field names are validated against a strict regex to prevent SQL injection.
    Only alphanumeric characters and underscores are allowed.
    """
    if not fields:
        return {}

    # Validate every field name
    safe_fields = []
    for f in fields:
        if not _VALID_COLUMN_RE.match(f):
            raise ValueError(f"Invalid column name: {f!r}")
        safe_fields.append(f)

    columns = ", ".join(safe_fields)
    query = f"SELECT {columns} FROM document_metadata WHERE row_key = ?"

    conn_str = get_odbc_connection_string()
    with pyodbc.connect(conn_str) as conn:
        conn.add_output_converter(_SQL_SS_TIMESTAMPOFFSET, _handle_datetimeoffset)
        cursor = conn.cursor()
        cursor.execute(query, row_key)
        row = cursor.fetchone()

    if row is None:
        return {}

    return {field: row[i] for i, field in enumerate(safe_fields)}


# ---------------------------------------------------------------------------
# Private cursor-based helpers (used by load_all_indexing_data)
# ---------------------------------------------------------------------------


def _load_chunks_with_cursor(cursor, row_key: str, prefer_anonymised: bool = True) -> dict | None:
    """Load chunks using an existing cursor (no connection management)."""
    if prefer_anonymised:
        cursor.execute(
            "SELECT COUNT(*) FROM anonymisation_outputs WHERE row_key = ?",
            row_key,
        )
        anon_count = cursor.fetchone()[0]

        if anon_count > 0:
            cursor.execute("""
                SELECT a.chunk_index, a.content, a.chunk_type,
                       a.chunk_index_original, c.hierarchy_path,
                       c.breadcrumb, c.heading_line_count
                FROM anonymisation_outputs a
                LEFT JOIN chunking_outputs c
                    ON c.row_key = a.row_key
                    AND c.chunk_index = a.chunk_index_original
                WHERE a.row_key = ?
                ORDER BY a.chunk_index
            """, row_key)
            rows = cursor.fetchall()
            if not rows:
                return None
            chunks = []
            for r in rows:
                chunk = {
                    "chunk_index": r[0],
                    "content": r[1],
                    "chunk_type": r[2],
                    "hierarchy_path": r[4] or "",
                    "breadcrumb": r[5],
                    "heading_line_count": r[6] or 0,
                }
                chunks.append(chunk)
            return {"chunks": chunks}

    cursor.execute("""
        SELECT chunk_index, content, chunk_type, hierarchy_path,
               depth, start_line, end_line, rule_type, pattern_used,
               breadcrumb, heading_line_count
        FROM chunking_outputs
        WHERE row_key = ?
        ORDER BY chunk_index
    """, row_key)
    rows = cursor.fetchall()
    if not rows:
        return None
    chunks = []
    for r in rows:
        chunk = {
            "chunk_index": r[0],
            "content": r[1],
            "chunk_type": r[2],
            "hierarchy_path": r[3] or "",
            "depth": r[4],
            "start_line": r[5],
            "end_line": r[6],
            "rule_type": r[7],
            "pattern_used": r[8],
            "breadcrumb": r[9],
            "heading_line_count": r[10] or 0,
        }
        chunks.append(chunk)
    return {"chunks": chunks}


def _load_embeddings_with_cursor(cursor, row_key: str) -> dict | None:
    """Load embeddings using an existing cursor (no connection management)."""
    cursor.execute(
        "SELECT model, dims FROM embedding_runs WHERE row_key = ?",
        row_key,
    )
    run_row = cursor.fetchone()
    if run_row is None:
        return None

    model = run_row[0]
    dims = run_row[1]

    cursor.execute(
        "SELECT chunk_index, vector FROM embedding_outputs WHERE row_key = ? ORDER BY chunk_index",
        row_key,
    )
    embed_rows = cursor.fetchall()

    embeddings = {}
    for r in embed_rows:
        chunk_index = r[0]
        binary_vector = bytes(r[1])
        floats = list(struct.unpack(f"{dims}f", binary_vector))
        embeddings[str(chunk_index)] = floats

    # Returning an empty embeddings map is valid when embedding chunk filters
    # produced no eligible chunks for this document.
    return {"embeddings": embeddings, "model": model, "dims": dims}


def _load_metadata_with_cursor(cursor, row_key: str, fields: list[str]) -> dict:
    """Load document metadata using an existing cursor (no connection management)."""
    if not fields:
        return {}

    safe_fields = []
    for f in fields:
        if not _VALID_COLUMN_RE.match(f):
            raise ValueError(f"Invalid column name: {f!r}")
        safe_fields.append(f)

    columns = ", ".join(safe_fields)
    query = f"SELECT {columns} FROM document_metadata WHERE row_key = ?"

    cursor.execute(query, row_key)
    row = cursor.fetchone()

    if row is None:
        return {}

    return {field: row[i] for i, field in enumerate(safe_fields)}


def _load_field_extraction_with_cursor(cursor, row_key: str) -> dict | None:
    """Load field extraction output using an existing cursor (no connection management)."""
    cursor.execute(
        "SELECT model, fields, stopped, stop_field, stop_value, "
        "input_chars, prompt_tokens, completion_tokens "
        "FROM field_extraction_outputs WHERE row_key = ?",
        row_key,
    )
    row = cursor.fetchone()
    if row is None:
        return None
    return {
        "model": row[0],
        "fields": json.loads(row[1]),
        "stopped": bool(row[2]),
        "stop_field": row[3],
        "stop_value": row[4],
        "input_chars": row[5],
        "prompt_tokens": row[6],
        "completion_tokens": row[7],
    }


def _load_search_exclusions_with_cursor(cursor, row_key: str, source_index: str) -> dict:
    """Load active search exclusions for a document and target index using an existing cursor."""
    cursor.execute(
        """
        SELECT exclusion_scope, chunk_index
        FROM document_search_exclusions
        WHERE row_key = ?
          AND active = 1
          AND source_index = ?
        """,
        row_key,
        source_index,
    )
    rows = cursor.fetchall()

    document_excluded = False
    excluded_chunk_indices = []

    for row in rows:
        scope = row[0]
        chunk_index = row[1]
        if scope == "document":
            document_excluded = True
        elif scope == "chunk" and chunk_index is not None:
            excluded_chunk_indices.append(int(chunk_index))

    return {
        "document_excluded": document_excluded,
        "excluded_chunk_indices": sorted(set(excluded_chunk_indices)),
    }


# ---------------------------------------------------------------------------
# Consolidated loader
# ---------------------------------------------------------------------------


def load_all_indexing_data(row_key: str, config: dict) -> dict:
    """Load all indexing data in a single connection (chunks, embeddings, metadata, field extraction).

    Returns dict with keys: chunks, embeddings, metadata, field_extraction, search_exclusions.
    Any value may be None if the data is not found.
    """
    conn_str = get_odbc_connection_string()
    with pyodbc.connect(conn_str) as conn:
        conn.add_output_converter(_SQL_SS_TIMESTAMPOFFSET, _handle_datetimeoffset)
        cursor = conn.cursor()

        # 1. Load chunks (prefer anonymised)
        chunks_data = _load_chunks_with_cursor(cursor, row_key, prefer_anonymised=True)

        # 2. Load embeddings
        embedding_data = _load_embeddings_with_cursor(cursor, row_key)

        # 3. Load document metadata
        metadata_fields_config = config.get("metadata_fields", [])
        source_fields = [mf["source"] for mf in metadata_fields_config if "source" in mf]
        metadata = _load_metadata_with_cursor(cursor, row_key, source_fields) if source_fields else {}

        # 4. Load field extraction (if configured)
        field_extraction = None
        if config.get("include_field_extraction"):
            field_extraction = _load_field_extraction_with_cursor(cursor, row_key)

        # 5. Load active search exclusions for the current target index
        search_exclusions = _load_search_exclusions_with_cursor(
            cursor,
            row_key,
            config["index_name"],
        )

    return {
        "chunks": chunks_data,
        "embeddings": embedding_data,
        "metadata": metadata,
        "field_extraction": field_extraction,
        "search_exclusions": search_exclusions,
    }


def save_results(row_key: str, output: dict, step_id: str = STEP_ID) -> None:
    """Upsert indexing results into indexing_outputs and mark step as done (single transaction)."""
    conn_str = get_odbc_connection_string()
    with pyodbc.connect(conn_str, autocommit=False) as conn:
        cursor = conn.cursor()

        cursor.execute("""
            MERGE indexing_outputs AS target
            USING (SELECT ? AS row_key) AS source
                ON target.row_key = source.row_key
            WHEN MATCHED THEN UPDATE SET
                index_name = ?,
                documents_indexed = ?,
                errors = ?,
                total_chunks = ?,
                documents_built = ?,
                error_details = ?,
                completed_at = SYSDATETIMEOFFSET()
            WHEN NOT MATCHED THEN INSERT
                (row_key, index_name, documents_indexed, errors, total_chunks, documents_built, error_details)
                VALUES (?, ?, ?, ?, ?, ?, ?);
        """,
            row_key,
            output.get("index_name", ""),
            output.get("documents_indexed", 0),
            output.get("errors", 0),
            output.get("total_chunks"),
            output.get("documents_built"),
            output.get("error_details"),
            row_key,
            output.get("index_name", ""),
            output.get("documents_indexed", 0),
            output.get("errors", 0),
            output.get("total_chunks"),
            output.get("documents_built"),
            output.get("error_details"),
        )

        cursor.execute(
            "UPDATE document_step_state SET is_done = 1, error = NULL, completed_at = SYSDATETIMEOFFSET() "
            "WHERE row_key = ? AND step_id = ?",
            row_key,
            step_id,
        )

        conn.commit()


def set_error(row_key: str, error: str, step_id: str = STEP_ID) -> None:
    """Record indexing failure on document_step_state."""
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
