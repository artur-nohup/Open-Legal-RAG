"""
Bulk-check whether blobs referenced in document_metadata actually exist
in Azure Blob Storage, and update document_system_state.blob_exists.

Strategy: set-difference approach.
  1. list_blobs() streams the entire container listing → Python set
  2. Query SQL for all (row_key, blob_url) from document_metadata
  3. Parse blob paths, diff against the storage set
  4. Batch-UPDATE document_system_state in chunks

Much faster than per-blob HEAD requests: list_blobs() handles 727K+ entries
in a single paged API call.

Usage:
    export SQL_CONNECTION_STRING="Server=tcp:REDACTED.database.windows.net,1433;Database=datamanager;User ID=REDACTED;Password=...;Encrypt=true"
    export BLOB_STORAGE_ACCOUNT_NAME=REDACTED   # optional
    python applications/scripts/check_blob_exists.py

Prerequisites:
    - Your local IP must be in the storage account firewall allowlist
    - Your local IP must be in the SQL server firewall allowlist
    - You must be logged in via az login (DefaultAzureCredential)
"""

import logging
import os
import sys
from urllib.parse import urlparse

import pyodbc
from azure.identity import DefaultAzureCredential
from azure.storage.blob import ContainerClient

# Allow running from repo root: add shared/ to path for pipeline_common
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "shared"))
from pipeline_common import get_odbc_connection_string  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger(__name__)
logging.getLogger("azure").setLevel(logging.WARNING)

CONTAINER_NAME = "documents"
BATCH_SIZE = 10_000


def list_storage_blobs(account_name: str) -> set[str]:
    """List all blob names in the documents container."""
    account_url = f"https://{account_name}.blob.core.windows.net"
    credential = DefaultAzureCredential()
    client = ContainerClient(
        account_url=account_url,
        container_name=CONTAINER_NAME,
        credential=credential,
    )

    logger.info("Listing blobs in %s/%s ...", account_url, CONTAINER_NAME)
    blobs = set()
    for blob in client.list_blobs():
        blobs.add(blob.name)
        if len(blobs) % 100_000 == 0:
            logger.info("  ... listed %d blobs so far", len(blobs))

    logger.info("Total blobs in storage: %d", len(blobs))
    client.close()
    return blobs


def load_sql_documents(conn: pyodbc.Connection) -> list[tuple[str, str]]:
    """Load (row_key, blob_url) from document_metadata."""
    logger.info("Querying document_metadata for all blob_urls ...")
    cursor = conn.cursor()
    cursor.execute("SELECT row_key, blob_url FROM document_metadata WHERE blob_url IS NOT NULL")
    rows = cursor.fetchall()
    cursor.close()
    logger.info("Total documents in SQL: %d", len(rows))
    return [(r[0], r[1]) for r in rows]


def parse_blob_path(blob_url: str) -> str | None:
    """Extract 'container/blob_path' from a full blob URL, then return just the blob_path
    if the container matches CONTAINER_NAME."""
    parsed = urlparse(blob_url)
    path_parts = parsed.path.lstrip("/").split("/", 1)
    if len(path_parts) < 2:
        return None
    container, blob_path = path_parts
    if container != CONTAINER_NAME:
        return None
    return blob_path


def batch_update(conn: pyodbc.Connection, row_keys: list[str], blob_exists: int) -> int:
    """Update document_system_state.blob_exists for a batch of row_keys.

    Uses a temp table + JOIN approach to avoid the 2100-parameter limit
    in SQL Server.
    """
    if not row_keys:
        return 0

    cursor = conn.cursor()
    cursor.execute(
        "CREATE TABLE #blob_check (row_key NVARCHAR(100) NOT NULL PRIMARY KEY)"
    )
    cursor.fast_executemany = True

    updated = 0
    for i in range(0, len(row_keys), BATCH_SIZE):
        chunk = row_keys[i : i + BATCH_SIZE]

        cursor.executemany(
            "INSERT INTO #blob_check (row_key) VALUES (?)",
            [(k,) for k in chunk],
        )

        cursor.execute(
            "MERGE document_system_state AS tgt "
            "USING #blob_check AS src ON tgt.row_key = src.row_key "
            "WHEN MATCHED THEN UPDATE SET blob_exists = ? "
            "WHEN NOT MATCHED THEN INSERT (row_key, blob_exists) VALUES (src.row_key, ?);",
            blob_exists,
            blob_exists,
        )
        updated += cursor.rowcount

        cursor.execute("TRUNCATE TABLE #blob_check")
        conn.commit()

        batch_num = i // BATCH_SIZE + 1
        if batch_num % 10 == 0:
            logger.info(
                "  ... updated %d/%d rows (blob_exists=%d)",
                min(i + BATCH_SIZE, len(row_keys)),
                len(row_keys),
                blob_exists,
            )

    cursor.execute("DROP TABLE #blob_check")
    conn.commit()
    cursor.close()

    return updated


def main() -> None:
    account_name = os.environ.get("BLOB_STORAGE_ACCOUNT_NAME", "REDACTED")

    storage_blobs = list_storage_blobs(account_name)
    conn = pyodbc.connect(get_odbc_connection_string(), autocommit=False)
    documents = load_sql_documents(conn)

    present_keys: list[str] = []
    missing_keys: list[str] = []
    skipped = 0

    for row_key, blob_url in documents:
        blob_path = parse_blob_path(blob_url)
        if blob_path is None:
            skipped += 1
            continue

        if blob_path in storage_blobs:
            present_keys.append(row_key)
        else:
            missing_keys.append(row_key)

    logger.info(
        "Diff complete: present=%d, missing=%d, skipped=%d",
        len(present_keys),
        len(missing_keys),
        skipped,
    )

    updated_present = batch_update(conn, present_keys, 1)
    updated_missing = batch_update(conn, missing_keys, 0)

    logger.info(
        "Updated document_system_state: blob_exists=1 → %d rows, blob_exists=0 → %d rows",
        updated_present,
        updated_missing,
    )

    conn.close()
    logger.info("Done.")


if __name__ == "__main__":
    main()
