"""Dual-watermark polling of corporate SQL Server (REDACTED).

Watermark 1: tblDocVersion.CreateDate — catches new documents + new versions
Watermark 2: tblDocument.ModifyDate   — catches metadata-only changes (title, tray)

Both queries are deduplicated in SQLite by (doc_id, doc_version).
"""

import logging
from datetime import datetime
from typing import Optional

import pymssql

from .config import Config

logger = logging.getLogger(__name__)

# Shared JOIN fragment for dossier resolution
_JOIN_FRAGMENT = """
    LEFT JOIN tblObject o ON d.ID = o.ID
    LEFT JOIN tblObject c ON o.ContainerID = c.ID
    LEFT JOIN REDACTED.dbo.Dossiers dos ON c.LegacyGUID = dos.DmsIdent
"""

# Watermark 1: New docs + new versions via tblDocVersion.CreateDate
_SQL_NEW_VERSIONS = """
SELECT TOP {batch_size}
       d.ID           AS doc_id,
       d.Filename     AS filename,
       d.Extension    AS extension,
       d.Titel        AS title,
       d.CreateDate   AS create_date,
       d.ModifyDate   AS modify_date,
       d.TrayId       AS tray_id,
       d.TrayName     AS tray_name,
       d.TrayNumber   AS tray_number,
       d.CreateUser   AS create_user,
       dv.DocVersion  AS doc_version,
       dv.ContentID   AS content_id,
       dv.StoreID     AS store_id,
       dv.CreateDate  AS version_date,
       o.ContainerID  AS container_id,
       dos.DossierId      AS dossier_id,
       dos.ReferenceNumber AS dossier_reference,
       dos.DossierName     AS dossier_name
FROM tblDocument d
JOIN tblDocVersion dv ON d.ID = dv.ID
    AND dv.DocVersion = (SELECT MAX(DocVersion) FROM tblDocVersion WHERE ID = d.ID)
{joins}
WHERE dv.CreateDate > %s
   OR (dv.CreateDate = %s AND d.ID > %s)
ORDER BY dv.CreateDate ASC, d.ID ASC
"""

# Watermark 2: Metadata-only changes via tblDocument.ModifyDate
_SQL_METADATA_CHANGES = """
SELECT TOP {batch_size}
       d.ID           AS doc_id,
       d.Filename     AS filename,
       d.Extension    AS extension,
       d.Titel        AS title,
       d.CreateDate   AS create_date,
       d.ModifyDate   AS modify_date,
       d.TrayId       AS tray_id,
       d.TrayName     AS tray_name,
       d.TrayNumber   AS tray_number,
       d.CreateUser   AS create_user,
       dv.DocVersion  AS doc_version,
       dv.ContentID   AS content_id,
       dv.StoreID     AS store_id,
       o.ContainerID  AS container_id,
       dos.DossierId      AS dossier_id,
       dos.ReferenceNumber AS dossier_reference,
       dos.DossierName     AS dossier_name
FROM tblDocument d
JOIN tblDocVersion dv ON d.ID = dv.ID
    AND dv.DocVersion = (SELECT MAX(DocVersion) FROM tblDocVersion WHERE ID = d.ID)
{joins}
WHERE d.ModifyDate > %s
   OR (d.ModifyDate = %s AND d.ID > %s)
ORDER BY d.ModifyDate ASC, d.ID ASC
"""


def _connect(cfg: Config) -> pymssql.Connection:
    return pymssql.connect(
        server=cfg.corp_sql_host,
        port=cfg.corp_sql_port,
        user=cfg.corp_sql_user,
        password=cfg.corp_sql_password,
        database=cfg.corp_sql_database,
        as_dict=True,
        login_timeout=15,
        timeout=60,
    )


def _safe_str(val) -> Optional[str]:
    """Convert SQL value to string, returning None for NULL/None."""
    if val is None:
        return None
    return str(val)


def _parse_watermark_date(val: str) -> datetime:
    """Parse a watermark date string to a datetime for pymssql.

    Watermark strings come in several formats depending on source:
    - '1900-01-01'                (initial/empty)
    - '2026-01-15 10:30:45.123'   (ODBC style 121 from Azure SQL init)
    - '2026-01-15 10:30:45'       (Python str(datetime))

    Passing a datetime object to pymssql avoids DATEFORMAT mismatches
    on the corporate SQL Server (which may use DMY).
    """
    if not val:
        return datetime(1900, 1, 1)
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(val, fmt)
        except ValueError:
            continue
    return datetime.fromisoformat(val)


def _row_to_metadata(row: dict) -> dict:
    """Convert a SQL row to the metadata dict stored in SQLite."""
    return {
        "doc_id": row["doc_id"],
        "filename": _safe_str(row.get("filename")),
        "extension": _safe_str(row.get("extension")),
        "title": _safe_str(row.get("title")),
        "create_date": _safe_str(row.get("create_date")),
        "modify_date": _safe_str(row.get("modify_date")),
        "tray_id": _safe_str(row.get("tray_id")),
        "tray_name": _safe_str(row.get("tray_name")),
        "tray_number": _safe_str(row.get("tray_number")),
        "doc_version": row["doc_version"],
        "content_id": row.get("content_id"),
        "store_id": row.get("store_id"),
        "create_user": _safe_str(row.get("create_user")),
        "container_id": _safe_str(row.get("container_id")),
        "dossier_id": _safe_str(row.get("dossier_id")),
        "dossier_reference": _safe_str(row.get("dossier_reference")),
        "dossier_name": _safe_str(row.get("dossier_name")),
    }


# -- Reconciliation queries --

_SQL_ALL_DOC_VERSIONS = """
SELECT d.ID AS doc_id, MAX(dv.DocVersion) AS max_version, d.ModifyDate AS modify_date
FROM tblDocument d
JOIN tblDocVersion dv ON d.ID = dv.ID
GROUP BY d.ID, d.ModifyDate
"""

_SQL_DOCS_BY_IDS = """
SELECT d.ID           AS doc_id,
       d.Filename     AS filename,
       d.Extension    AS extension,
       d.Titel        AS title,
       d.CreateDate   AS create_date,
       d.ModifyDate   AS modify_date,
       d.TrayId       AS tray_id,
       d.TrayName     AS tray_name,
       d.TrayNumber   AS tray_number,
       d.CreateUser   AS create_user,
       dv.DocVersion  AS doc_version,
       dv.ContentID   AS content_id,
       dv.StoreID     AS store_id,
       dv.CreateDate  AS version_date,
       o.ContainerID  AS container_id,
       dos.DossierId      AS dossier_id,
       dos.ReferenceNumber AS dossier_reference,
       dos.DossierName     AS dossier_name
FROM tblDocument d
JOIN tblDocVersion dv ON d.ID = dv.ID
    AND dv.DocVersion = (SELECT MAX(DocVersion) FROM tblDocVersion WHERE ID = d.ID)
{joins}
WHERE d.ID IN ({placeholders})
"""


def get_all_doc_versions(cfg: Config) -> dict[int, tuple[int, Optional[str]]]:
    """Get all (doc_id -> (max_version, modify_date)) from corporate DB for reconciliation.

    Returns a dict of ~712K entries. Uses ~50 MB memory.
    """
    conn = _connect(cfg)
    try:
        with conn.cursor() as cur:
            cur.execute(_SQL_ALL_DOC_VERSIONS)
            result = {}
            for row in cur:
                result[row["doc_id"]] = (row["max_version"], _safe_str(row["modify_date"]))
    finally:
        conn.close()
    logger.info("Corporate reconciliation: %d documents", len(result))
    return result


def get_docs_by_ids(cfg: Config, doc_ids: list[int]) -> list[dict]:
    """Fetch full metadata for specific doc IDs (latest version per doc).

    Batches in groups of 500 to stay within SQL Server parameter limits.
    Returns list of change dicts ready for upsert_pending().
    """
    results = []
    batch_size = 500
    conn = _connect(cfg)
    try:
        with conn.cursor() as cur:
            for i in range(0, len(doc_ids), batch_size):
                batch = doc_ids[i:i + batch_size]
                placeholders = ",".join(["%s"] * len(batch))
                sql = _SQL_DOCS_BY_IDS.format(joins=_JOIN_FRAGMENT, placeholders=placeholders)
                cur.execute(sql, tuple(batch))
                for row in cur.fetchall():
                    meta = _row_to_metadata(row)
                    results.append({
                        "doc_id": row["doc_id"],
                        "doc_version": row["doc_version"],
                        "content_id": row.get("content_id"),
                        "store_id": row.get("store_id"),
                        "version_date": _safe_str(row.get("version_date")),
                        "modify_date": _safe_str(row.get("modify_date")),
                        "change_type": "new_version",
                        "metadata": meta,
                        "blob_needed": True,
                    })
    finally:
        conn.close()
    logger.info("Fetched full metadata for %d documents", len(results))
    return results


def poll_new_versions(cfg: Config, hwm_date: str, hwm_id: int,
                      batch_size: int = 500) -> list[dict]:
    """Poll for new documents and new versions since the watermark.

    Returns list of dicts with change_type='new_version'.
    """
    sql = _SQL_NEW_VERSIONS.format(joins=_JOIN_FRAGMENT, batch_size=batch_size)
    hwm_dt = _parse_watermark_date(hwm_date)
    conn = _connect(cfg)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, (hwm_dt, hwm_dt, hwm_id))
            rows = cur.fetchall()
    finally:
        conn.close()

    results = []
    for row in rows:
        meta = _row_to_metadata(row)
        results.append({
            "doc_id": row["doc_id"],
            "doc_version": row["doc_version"],
            "content_id": row.get("content_id"),
            "store_id": row.get("store_id"),
            "version_date": _safe_str(row.get("version_date")),
            "modify_date": _safe_str(row.get("modify_date")),
            "change_type": "new_version",
            "metadata": meta,
            "blob_needed": True,
        })
    logger.info("Watermark 1 (new versions): %d rows after %s / id=%d", len(results), hwm_date, hwm_id)
    return results


def poll_metadata_changes(cfg: Config, hwm_date: str, hwm_id: int,
                          batch_size: int = 500) -> list[dict]:
    """Poll for metadata-only changes (title, tray) since the watermark.

    Returns list of dicts with change_type='metadata_update'.
    """
    sql = _SQL_METADATA_CHANGES.format(joins=_JOIN_FRAGMENT, batch_size=batch_size)
    hwm_dt = _parse_watermark_date(hwm_date)
    conn = _connect(cfg)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, (hwm_dt, hwm_dt, hwm_id))
            rows = cur.fetchall()
    finally:
        conn.close()

    results = []
    for row in rows:
        meta = _row_to_metadata(row)
        results.append({
            "doc_id": row["doc_id"],
            "doc_version": row["doc_version"],
            "content_id": row.get("content_id"),
            "store_id": row.get("store_id"),
            "version_date": None,
            "modify_date": _safe_str(row.get("modify_date")),
            "change_type": "metadata_update",
            "metadata": meta,
            "blob_needed": False,  # Metadata-only — no blob re-upload
        })
    logger.info("Watermark 2 (metadata changes): %d rows after %s / id=%d", len(results), hwm_date, hwm_id)
    return results
