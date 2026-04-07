"""Azure SQL MERGE + pipeline trigger.

Uses pyodbc with managed identity (Azure AD access token) to:
1. MERGE batch into document_metadata (idempotent)
2. UPSERT into document_system_state for new documents
3. Call sp_sync_all_rules to evaluate pipeline rules
"""

import json
import logging
import struct
import time

import pyodbc

from .blob_sync import make_blob_name, make_partition_key, make_row_key
from .config import Config

logger = logging.getLogger(__name__)

# Azure SQL managed identity token
_TOKEN_URL = "https://database.windows.net/"

# MERGE into document_metadata — handles both inserts and updates
_SQL_CREATE_TEMP = """
CREATE TABLE #batch (
    row_key           NVARCHAR(100) NOT NULL PRIMARY KEY,
    partition_key     NVARCHAR(500),
    title             NVARCHAR(MAX),
    filename          NVARCHAR(500),
    extension         NVARCHAR(100),
    blob_name         NVARCHAR(MAX),
    blob_url          NVARCHAR(MAX),
    content_id        NVARCHAR(500),
    doc_version       NVARCHAR(500),
    create_date       DATETIMEOFFSET,
    modify_date       DATETIMEOFFSET,
    create_user       NVARCHAR(500),
    file_size         BIGINT,
    tray_id           NVARCHAR(500),
    tray_name         NVARCHAR(MAX),
    tray_number       NVARCHAR(500),
    container_id      NVARCHAR(500),
    dossier_id        NVARCHAR(500),
    dossier_name      NVARCHAR(MAX),
    dossier_reference NVARCHAR(500),
    uploaded_at       DATETIMEOFFSET,
    change_type       NVARCHAR(50)
)
"""

_SQL_INSERT_TEMP = """
INSERT INTO #batch (
    row_key, partition_key, title, filename, extension, blob_name, blob_url,
    content_id, doc_version, create_date, modify_date, create_user, file_size,
    tray_id, tray_name, tray_number, container_id,
    dossier_id, dossier_name, dossier_reference, uploaded_at, change_type
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, SYSDATETIMEOFFSET(), ?)
"""

_SQL_MERGE = """
MERGE document_metadata_all AS t
USING #batch AS s ON t.row_key = s.row_key
WHEN MATCHED AND (
    s.change_type = 'new_version'
    OR t.modify_date IS NULL
    OR s.modify_date IS NULL
    OR t.modify_date < s.modify_date
    OR CAST(t.doc_version AS INT) < CAST(s.doc_version AS INT)
) THEN
    UPDATE SET
        t.title             = s.title,
        t.filename          = s.filename,
        t.extension         = s.extension,
        t.blob_name         = COALESCE(s.blob_name, t.blob_name),
        t.blob_url          = COALESCE(s.blob_url, t.blob_url),
        t.content_id        = s.content_id,
        t.doc_version       = s.doc_version,
        t.modify_date       = s.modify_date,
        t.create_user       = COALESCE(s.create_user, t.create_user),
        t.file_size         = COALESCE(s.file_size, t.file_size),
        t.tray_id           = s.tray_id,
        t.tray_name         = s.tray_name,
        t.tray_number       = s.tray_number,
        t.container_id      = s.container_id,
        t.dossier_id        = s.dossier_id,
        t.dossier_name      = s.dossier_name,
        t.dossier_reference = s.dossier_reference,
        t.uploaded_at       = s.uploaded_at
WHEN NOT MATCHED THEN
    INSERT (
        row_key, partition_key, title, filename, extension, blob_name, blob_url,
        content_id, doc_version, create_date, modify_date, create_user, file_size,
        tray_id, tray_name, tray_number, container_id,
        dossier_id, dossier_name, dossier_reference, uploaded_at
    ) VALUES (
        s.row_key, s.partition_key, s.title, s.filename, s.extension, s.blob_name, s.blob_url,
        s.content_id, s.doc_version, s.create_date, s.modify_date, s.create_user, s.file_size,
        s.tray_id, s.tray_name, s.tray_number, s.container_id,
        s.dossier_id, s.dossier_name, s.dossier_reference, s.uploaded_at
    )
OUTPUT $action AS merge_action, inserted.row_key AS row_key;
"""

# For newly INSERTed rows: create system state + trigger pipeline
_SQL_UPSERT_SYSTEM_STATE = """
MERGE document_system_state AS t
USING (SELECT ? AS row_key) AS s ON t.row_key = s.row_key
WHEN NOT MATCHED THEN
    INSERT (row_key, first_seen_at, last_synced_at)
    VALUES (s.row_key, SYSDATETIMEOFFSET(), SYSDATETIMEOFFSET())
WHEN MATCHED THEN
    UPDATE SET last_synced_at = SYSDATETIMEOFFSET();
"""

# Set blob_exists flag on document_system_state after successful blob operations
_SQL_SET_BLOB_EXISTS = """
UPDATE document_system_state
SET blob_exists = ?
WHERE row_key = ?
"""

_SQL_SYNC_RULES = "EXEC sp_sync_all_rules;"


_token_cache: bytes | None = None
_token_expiry: float = 0.0
_TOKEN_TTL = 50 * 60  # 50 minutes (tokens valid for 60)


def _get_azure_token() -> bytes:
    """Fetch Azure AD token for SQL via managed identity (IMDS).

    Cached with a 50-minute TTL to avoid hitting IMDS on every push.
    """
    global _token_cache, _token_expiry
    if _token_cache is not None and time.monotonic() < _token_expiry:
        return _token_cache

    import json as _json
    import urllib.request

    url = (
        "http://169.254.169.254/metadata/identity/oauth2/token"
        "?api-version=2019-08-01&resource=https://database.windows.net/"
    )
    req = urllib.request.Request(url, headers={"Metadata": "true"})
    with urllib.request.urlopen(req, timeout=5) as resp:
        token = _json.loads(resp.read())["access_token"]

    # pyodbc needs the token as a binary struct for SQL_COPT_SS_ACCESS_TOKEN
    token_bytes = token.encode("utf-16-le")
    packed = struct.pack(f"<I{len(token_bytes)}s", len(token_bytes), token_bytes)

    _token_cache = packed
    _token_expiry = time.monotonic() + _TOKEN_TTL
    logger.debug("IMDS token refreshed (next refresh in %d min)", _TOKEN_TTL // 60)
    return _token_cache


def _connect(cfg: Config) -> pyodbc.Connection:
    """Connect to Azure SQL with managed identity."""
    conn_str = (
        f"DRIVER={{ODBC Driver 18 for SQL Server}};"
        f"SERVER={cfg.azure_sql_server};"
        f"DATABASE={cfg.azure_sql_database};"
        f"Connection Timeout=120;"
    )
    token = _get_azure_token()
    conn = pyodbc.connect(conn_str, attrs_before={1256: token})
    return conn


def _parse_date(val: str) -> str:
    """Parse a corporate DB date string for Azure SQL DATETIMEOFFSET.

    Corporate dates come as ISO strings from pymssql. Return as-is
    for DATETIMEOFFSET columns — SQL Server handles the conversion.
    """
    if not val:
        return None
    return val


def _build_temp_row(cfg: Config, row: dict,
                    file_sizes: dict[str, int] | None = None) -> tuple:
    """Build a parameter tuple for inserting one row into #batch."""
    meta = json.loads(row["metadata_json"])
    doc_id = row["doc_id"]
    doc_version = row["doc_version"]
    change_type = row["change_type"]

    row_key = make_row_key(doc_id, doc_version)
    partition_key = make_partition_key(doc_id)
    filename = meta.get("filename") or "unnamed"
    extension = meta.get("extension") or "bin"

    # Build blob_name and blob_url for new versions
    if change_type == "new_version":
        blob_name = make_blob_name(doc_id, doc_version, filename, extension)
        blob_url = (
            f"https://{cfg.blob_storage_account}.blob.core.windows.net/"
            f"{cfg.blob_container}/{blob_name}"
        )
    else:
        blob_name = None
        blob_url = None

    # file_size comes from blob sync (os.path.getsize on ContentStore file)
    file_size = (file_sizes or {}).get(row_key)

    return (
        row_key,
        partition_key,
        meta.get("title"),
        filename,
        extension,
        blob_name,
        blob_url,
        str(meta.get("content_id") or ""),
        str(doc_version),
        _parse_date(meta.get("create_date")),
        _parse_date(meta.get("modify_date")),
        meta.get("create_user"),
        file_size,
        meta.get("tray_id"),
        meta.get("tray_name"),
        meta.get("tray_number"),
        meta.get("container_id"),
        meta.get("dossier_id"),
        meta.get("dossier_name"),
        meta.get("dossier_reference"),
        change_type,
    )


def _execute_merge(cfg: Config, cursor, rows: list[dict],
                   file_sizes: dict[str, int] | None = None) -> tuple[list[str], list[str]]:
    """Create temp table, populate it, run MERGE, upsert system state, sync rules.

    Returns (inserted_row_keys, updated_row_keys).
    """
    cursor.execute("IF OBJECT_ID('tempdb..#batch') IS NOT NULL DROP TABLE #batch")
    cursor.execute(_SQL_CREATE_TEMP)
    params = [_build_temp_row(cfg, row, file_sizes) for row in rows]
    cursor.fast_executemany = True
    cursor.executemany(_SQL_INSERT_TEMP, params)
    cursor.fast_executemany = False

    cursor.execute(_SQL_MERGE)
    inserted = []
    updated = []
    for merge_row in cursor.fetchall():
        action = merge_row.merge_action
        rk = merge_row.row_key
        if action == "INSERT":
            inserted.append(rk)
        elif action == "UPDATE":
            updated.append(rk)

    all_rks = inserted + updated
    if all_rks:
        cursor.fast_executemany = True
        cursor.executemany(_SQL_UPSERT_SYSTEM_STATE, [(rk,) for rk in all_rks])
        cursor.fast_executemany = False

    if cfg.enable_sync_rules:
        try:
            cursor.execute(_SQL_SYNC_RULES)
        except pyodbc.Error as e:
            logger.warning("sp_sync_all_rules failed (non-fatal): %s", e)
    else:
        logger.debug("sp_sync_all_rules skipped (ENABLE_SYNC_RULES not set)")

    return inserted, updated


def push_batch(
    cfg: Config,
    pending_rows: list[dict],
    blob_uploaded_keys: set[str] | None = None,
    blob_missing_keys: set[str] | None = None,
    file_sizes: dict[str, int] | None = None,
) -> tuple[list[str], list[str], int, list[str]]:
    """MERGE a batch of pending changes into Azure SQL.

    Args:
        cfg: Application config.
        pending_rows: Rows to push.
        blob_uploaded_keys: row_keys whose blobs were successfully uploaded.
        blob_missing_keys: row_keys whose ContentStore files were missing.
        file_sizes: row_key -> file size in bytes (from blob sync).

    Returns (inserted_row_keys, updated_row_keys, error_count, failed_row_keys).
    """
    if not pending_rows:
        return [], [], 0, []

    blob_uploaded_keys = blob_uploaded_keys or set()
    blob_missing_keys = blob_missing_keys or set()

    conn = _connect(cfg)
    errors = 0
    failed_row_keys: list[str] = []
    try:
        cursor = conn.cursor()

        # Try batch MERGE first
        try:
            inserted, updated = _execute_merge(cfg, cursor, pending_rows, file_sizes)
        except Exception:
            logger.warning("Batch MERGE failed, falling back to single-row processing",
                           exc_info=True)
            conn.rollback()

            # Fall back to single-row MERGEs to isolate bad rows
            inserted, updated = [], []
            for row in pending_rows:
                rk = make_row_key(row["doc_id"], row["doc_version"])
                try:
                    cursor2 = conn.cursor()
                    ins, upd = _execute_merge(cfg, cursor2, [row], file_sizes)
                    conn.commit()
                    inserted.extend(ins)
                    updated.extend(upd)
                except Exception:
                    logger.exception("Single-row MERGE failed for row_key=%s", rk)
                    conn.rollback()
                    failed_row_keys.append(rk)
                    errors += 1

            logger.info("Single-row fallback: %d inserted, %d updated, %d failed",
                        len(inserted), len(updated), len(failed_row_keys))

            # Set blob_exists in a separate transaction after single-row fallback
            if blob_uploaded_keys or blob_missing_keys:
                try:
                    cursor3 = conn.cursor()
                    _set_blob_exists(cursor3, blob_uploaded_keys, blob_missing_keys)
                    conn.commit()
                except Exception:
                    logger.warning("blob_exists update failed after single-row fallback",
                                   exc_info=True)
                    conn.rollback()
        else:
            # Batch succeeded — set blob_exists flags and commit
            _set_blob_exists(cursor, blob_uploaded_keys, blob_missing_keys)
            conn.commit()
            logger.info("Azure SQL MERGE: %d inserted, %d updated", len(inserted), len(updated))

        return inserted, updated, errors, failed_row_keys

    except Exception:
        logger.exception("Azure SQL push failed")
        conn.rollback()
        errors = len(pending_rows)
        return [], [], errors, []

    finally:
        conn.close()


def _set_blob_exists(cursor, uploaded_keys: set[str], missing_keys: set[str]):
    """Set blob_exists on document_system_state for known blob outcomes."""
    for rk in uploaded_keys:
        cursor.execute(_SQL_SET_BLOB_EXISTS, (1, rk))
    for rk in missing_keys:
        cursor.execute(_SQL_SET_BLOB_EXISTS, (0, rk))


def get_all_doc_versions(cfg: Config) -> dict[int, tuple[int, str | None]]:
    """Get all (doc_id -> (max_version, modify_date)) from Azure SQL for reconciliation.

    Parses doc_id and version from row_key format '{doc_id}_v{version}'.
    Returns a dict of ~712K entries.
    """
    conn = _connect(cfg)
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT
                CAST(LEFT(row_key, CHARINDEX('_v', row_key) - 1) AS BIGINT) AS doc_id,
                MAX(CAST(SUBSTRING(row_key, CHARINDEX('_v', row_key) + 2, LEN(row_key)) AS INT)) AS max_version,
                MAX(CONVERT(NVARCHAR(23), CAST(modify_date AS DATETIME), 121)) AS modify_date
            FROM document_metadata_all
            GROUP BY CAST(LEFT(row_key, CHARINDEX('_v', row_key) - 1) AS BIGINT)
        """)
        result = {}
        for row in cursor.fetchall():
            result[row.doc_id] = (row.max_version, row.modify_date)
    finally:
        conn.close()
    logger.info("Azure SQL reconciliation: %d documents", len(result))
    return result


def get_max_modify_date(cfg: Config) -> tuple[str, int]:
    """Get the latest modify_date from Azure SQL for watermark initialization.

    Returns (max_modify_date_str, max_doc_id) or ('1900-01-01', 0) if empty.
    Uses style 121 (ODBC canonical: YYYY-MM-DD HH:MM:SS.mmm) for compatibility
    with the corporate SQL Server datetime columns.
    """
    conn = _connect(cfg)
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT
                COALESCE(CONVERT(NVARCHAR(23), CAST(MAX(modify_date) AS DATETIME), 121), '1900-01-01') AS max_modify,
                COALESCE(MAX(CAST(LEFT(row_key, CHARINDEX('_v', row_key) - 1) AS BIGINT)), 0) AS max_id
            FROM document_metadata_all
            WHERE modify_date IS NOT NULL
        """)
        row = cursor.fetchone()
        return row.max_modify, row.max_id
    finally:
        conn.close()


def get_max_version_date(cfg: Config) -> tuple[str, int]:
    """Get the latest uploaded_at from Azure SQL for version watermark initialization.

    Uses uploaded_at as a proxy for version_date (the initial migration sets
    uploaded_at to the time of upload, which is after all corporate CreateDates).

    Returns (max_date_str, max_doc_id) or ('1900-01-01', 0) if empty.
    """
    conn = _connect(cfg)
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT
                COALESCE(CONVERT(NVARCHAR(23), CAST(MAX(uploaded_at) AS DATETIME), 121), '1900-01-01') AS max_date,
                COALESCE(MAX(CAST(LEFT(row_key, CHARINDEX('_v', row_key) - 1) AS BIGINT)), 0) AS max_id
            FROM document_metadata_all
        """)
        row = cursor.fetchone()
        return row.max_date, row.max_id
    finally:
        conn.close()
