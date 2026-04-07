"""Verification tool: cross-check naming conventions against live Azure data.

Samples already-migrated documents from the corporate DB, computes the blob name /
row_key / content_store path that the sync daemon would generate, and checks whether
they match what actually exists in Azure Blob Storage and Azure SQL.

Usage:
    python -m doc_sync.verify                        # sample 100 random docs
    python -m doc_sync.verify --sample 500           # sample 500
    python -m doc_sync.verify --doc-id 10014572117   # check a specific doc
    python -m doc_sync.verify --output report.csv    # write CSV report
"""

import argparse
import csv
import json
import logging
import os
import struct
import sys
import urllib.request
from dataclasses import dataclass, field
from typing import Optional

import pymssql

from .blob_sync import make_blob_name, make_partition_key, make_row_key
from .config import Config
from .content_store import content_store_path

logger = logging.getLogger("doc_sync.verify")


@dataclass
class VerifyResult:
    doc_id: int
    doc_version: int
    content_id: int
    filename: str
    extension: str
    computed_row_key: str
    computed_partition_key: str
    computed_blob_name: str
    computed_content_path: str
    # Check results
    content_file_exists: Optional[bool] = None
    blob_exists: Optional[bool] = None
    azure_row_exists: Optional[bool] = None
    azure_blob_name: Optional[str] = None  # blob_name stored in Azure SQL
    blob_name_matches: Optional[bool] = None
    row_key_matches: Optional[bool] = None
    errors: list = field(default_factory=list)


def _fetch_sample_docs(cfg: Config, sample_size: int, doc_id: int = None) -> list[dict]:
    """Fetch documents from corporate DB for verification.

    If doc_id is given, fetch that specific document.
    Otherwise, sample random already-existing documents (spread across the ID range).
    """
    conn = pymssql.connect(
        server=cfg.corp_sql_host,
        port=cfg.corp_sql_port,
        user=cfg.corp_sql_user,
        password=cfg.corp_sql_password,
        database=cfg.corp_sql_database,
        as_dict=True,
        login_timeout=15,
        timeout=60,
    )

    try:
        with conn.cursor() as cur:
            if doc_id:
                cur.execute("""
                    SELECT d.ID AS doc_id, d.Filename AS filename, d.Extension AS extension,
                           d.Titel AS title, d.CreateDate AS create_date, d.ModifyDate AS modify_date,
                           dv.DocVersion AS doc_version, dv.ContentID AS content_id, dv.StoreID AS store_id
                    FROM tblDocument d
                    JOIN tblDocVersion dv ON d.ID = dv.ID
                        AND dv.DocVersion = (SELECT MAX(DocVersion) FROM tblDocVersion WHERE ID = d.ID)
                    WHERE d.ID = %s
                """, (doc_id,))
            else:
                # Sample evenly across the ID range: compute target IDs,
                # then fetch the nearest doc >= each target in separate queries
                cur.execute("SELECT MIN(ID) AS min_id, MAX(ID) AS max_id FROM tblDocument")
                bounds = cur.fetchone()
                min_id, max_id = bounds["min_id"], bounds["max_id"]
                step = max(1, (max_id - min_id) // sample_size)

                all_rows = []
                for i in range(sample_size):
                    target = min_id + i * step
                    cur.execute("""
                        SELECT TOP 1
                               d.ID AS doc_id, d.Filename AS filename, d.Extension AS extension,
                               d.Titel AS title, d.CreateDate AS create_date, d.ModifyDate AS modify_date,
                               dv.DocVersion AS doc_version, dv.ContentID AS content_id, dv.StoreID AS store_id
                        FROM tblDocument d
                        JOIN tblDocVersion dv ON d.ID = dv.ID
                            AND dv.DocVersion = (SELECT MAX(DocVersion) FROM tblDocVersion WHERE ID = d.ID)
                        WHERE d.ID >= %s
                        ORDER BY d.ID ASC
                    """, (target,))
                    row = cur.fetchone()
                    if row:
                        all_rows.append(row)
                return all_rows

            return cur.fetchall()
    finally:
        conn.close()


def _check_blob_exists(cfg: Config, blob_name: str) -> bool:
    """Check if a blob exists in Azure Blob Storage."""
    from azure.identity import ManagedIdentityCredential
    from azure.storage.blob import BlobServiceClient

    credential = ManagedIdentityCredential()
    blob_service = BlobServiceClient(
        account_url=f"https://{cfg.blob_storage_account}.blob.core.windows.net",
        credential=credential,
    )
    blob_client = blob_service.get_blob_client(cfg.blob_container, blob_name)
    return blob_client.exists()


def _check_azure_sql_rows(cfg: Config, row_keys: list[str]) -> dict[str, dict]:
    """Look up row_keys in Azure SQL document_metadata.

    Returns {row_key: {blob_name, partition_key}} for rows that exist.
    """
    if not row_keys:
        return {}

    import pyodbc

    # Get managed identity token
    url = (
        "http://169.254.169.254/metadata/identity/oauth2/token"
        "?api-version=2019-08-01&resource=https://database.windows.net/"
    )
    req = urllib.request.Request(url, headers={"Metadata": "true"})
    with urllib.request.urlopen(req, timeout=5) as resp:
        token = json.loads(resp.read())["access_token"]
    token_bytes = token.encode("utf-16-le")
    token_struct = struct.pack(f"<I{len(token_bytes)}s", len(token_bytes), token_bytes)

    conn_str = (
        f"DRIVER={{ODBC Driver 18 for SQL Server}};"
        f"SERVER={cfg.azure_sql_server};"
        f"DATABASE={cfg.azure_sql_database};"
    )
    conn = pyodbc.connect(conn_str, attrs_before={1256: token_struct})

    try:
        cursor = conn.cursor()
        results = {}
        # Query in batches of 100 to avoid huge IN clauses
        for i in range(0, len(row_keys), 100):
            batch = row_keys[i : i + 100]
            placeholders = ",".join(["?"] * len(batch))
            cursor.execute(
                f"SELECT row_key, partition_key, blob_name "
                f"FROM document_metadata WHERE row_key IN ({placeholders})",
                batch,
            )
            for row in cursor.fetchall():
                results[row.row_key] = {
                    "partition_key": row.partition_key,
                    "blob_name": row.blob_name,
                }
        return results
    finally:
        conn.close()


def verify_documents(cfg: Config, sample_size: int = 100,
                     doc_id: int = None, check_blob: bool = True,
                     check_sql: bool = True, check_content: bool = True) -> list[VerifyResult]:
    """Run verification against sampled documents.

    Returns a list of VerifyResult with match/mismatch info.
    """
    logger.info("Fetching sample documents from corporate DB...")
    docs = _fetch_sample_docs(cfg, sample_size, doc_id)
    logger.info("Fetched %d documents for verification", len(docs))

    results = []
    content_base = os.path.join(cfg.smb_mount, "ContentStore")

    # Pre-compute all row_keys for batch Azure SQL lookup
    row_key_map = {}  # row_key -> index in results
    for doc in docs:
        did = doc["doc_id"]
        dv = doc["doc_version"]
        cid = doc.get("content_id") or 0
        fname = str(doc.get("filename") or "unnamed")
        ext = str(doc.get("extension") or "bin")

        rk = make_row_key(did, dv)
        pk = make_partition_key(did)
        bn = make_blob_name(did, dv, fname, ext)
        cp = content_store_path(content_base, cid) if cid else ""

        r = VerifyResult(
            doc_id=did,
            doc_version=dv,
            content_id=cid,
            filename=fname,
            extension=ext,
            computed_row_key=rk,
            computed_partition_key=pk,
            computed_blob_name=bn,
            computed_content_path=cp,
        )
        results.append(r)
        row_key_map[rk] = len(results) - 1

    # Check ContentStore files
    if check_content:
        logger.info("Checking ContentStore file accessibility...")
        for r in results:
            if r.computed_content_path:
                r.content_file_exists = os.path.isfile(r.computed_content_path)

    # Batch check Azure SQL
    if check_sql:
        logger.info("Checking Azure SQL for %d row_keys...", len(row_key_map))
        try:
            azure_rows = _check_azure_sql_rows(cfg, list(row_key_map.keys()))
            for rk, idx in row_key_map.items():
                r = results[idx]
                if rk in azure_rows:
                    r.azure_row_exists = True
                    r.azure_blob_name = azure_rows[rk].get("blob_name")
                    r.row_key_matches = True  # row_key matched by definition (found by PK)
                    # Check if blob_name in Azure SQL matches what we'd generate
                    if r.azure_blob_name:
                        r.blob_name_matches = r.azure_blob_name == r.computed_blob_name
                    else:
                        r.blob_name_matches = None  # No blob_name in SQL to compare
                else:
                    r.azure_row_exists = False
                    r.row_key_matches = False
        except Exception as e:
            logger.warning("Azure SQL check failed: %s", e)
            for r in results:
                r.errors.append(f"SQL check failed: {e}")

    # Spot-check a subset of blobs (checking all would be slow)
    if check_blob:
        blob_check_count = min(20, len(results))
        logger.info("Spot-checking %d blobs in Azure Storage...", blob_check_count)
        try:
            for r in results[:blob_check_count]:
                r.blob_exists = _check_blob_exists(cfg, r.computed_blob_name)
        except Exception as e:
            logger.warning("Blob check failed: %s", e)
            for r in results[:blob_check_count]:
                if r.blob_exists is None:
                    r.errors.append(f"Blob check failed: {e}")

    return results


def print_report(results: list[VerifyResult]):
    """Print a human-readable verification report to stdout."""
    total = len(results)
    if total == 0:
        print("No documents to verify.")
        return

    # Aggregate stats
    content_found = sum(1 for r in results if r.content_file_exists is True)
    content_missing = sum(1 for r in results if r.content_file_exists is False)
    content_unchecked = sum(1 for r in results if r.content_file_exists is None)

    sql_found = sum(1 for r in results if r.azure_row_exists is True)
    sql_missing = sum(1 for r in results if r.azure_row_exists is False)
    sql_unchecked = sum(1 for r in results if r.azure_row_exists is None)

    blob_found = sum(1 for r in results if r.blob_exists is True)
    blob_missing = sum(1 for r in results if r.blob_exists is False)
    blob_unchecked = sum(1 for r in results if r.blob_exists is None)

    blob_name_match = sum(1 for r in results if r.blob_name_matches is True)
    blob_name_mismatch = sum(1 for r in results if r.blob_name_matches is False)

    print(f"\n{'='*70}")
    print(f"  SYNC DAEMON VERIFICATION REPORT  ({total} documents sampled)")
    print(f"{'='*70}")

    print(f"\n  ContentStore files:")
    print(f"    Found:     {content_found:>5}")
    print(f"    Missing:   {content_missing:>5}")
    print(f"    Unchecked: {content_unchecked:>5}")

    print(f"\n  Azure SQL row_key lookup:")
    print(f"    Found:     {sql_found:>5}")
    print(f"    Missing:   {sql_missing:>5}  (expected for docs not yet migrated)")
    print(f"    Unchecked: {sql_unchecked:>5}")

    print(f"\n  Blob name match (computed vs Azure SQL blob_name):")
    print(f"    Match:     {blob_name_match:>5}")
    print(f"    MISMATCH:  {blob_name_mismatch:>5}")

    print(f"\n  Azure Blob exists (spot-check):")
    print(f"    Found:     {blob_found:>5}")
    print(f"    Missing:   {blob_missing:>5}")
    print(f"    Unchecked: {blob_unchecked:>5}")

    # Show mismatches in detail
    mismatches = [r for r in results if r.blob_name_matches is False]
    if mismatches:
        print(f"\n{'='*70}")
        print(f"  BLOB NAME MISMATCHES ({len(mismatches)} found)")
        print(f"{'='*70}")
        for r in mismatches[:20]:  # Show first 20
            print(f"\n  doc_id={r.doc_id} v{r.doc_version}")
            print(f"    filename:  {r.filename!r}")
            print(f"    extension: {r.extension!r}")
            print(f"    computed:  {r.computed_blob_name}")
            print(f"    azure_sql: {r.azure_blob_name}")
        if len(mismatches) > 20:
            print(f"\n  ... and {len(mismatches) - 20} more (see CSV output)")

    # Show docs missing from Azure SQL (may be expected)
    sql_missing_rows = [r for r in results if r.azure_row_exists is False]
    if sql_missing_rows:
        print(f"\n  Note: {len(sql_missing_rows)} docs not found in Azure SQL.")
        print(f"  First 5:")
        for r in sql_missing_rows[:5]:
            print(f"    doc_id={r.doc_id} v{r.doc_version} -> row_key={r.computed_row_key}")

    # Show content file misses
    content_missing_rows = [r for r in results if r.content_file_exists is False]
    if content_missing_rows:
        print(f"\n  Warning: {len(content_missing_rows)} ContentStore files not accessible.")
        print(f"  First 5:")
        for r in content_missing_rows[:5]:
            print(f"    doc_id={r.doc_id} content_id={r.content_id}")
            print(f"    path: {r.computed_content_path}")

    # Overall verdict
    print(f"\n{'='*70}")
    if blob_name_mismatch == 0 and sql_found > 0:
        print(f"  RESULT: ALL CHECKS PASSED")
        print(f"  Blob naming convention matches Azure SQL for all {blob_name_match} verified docs.")
    elif blob_name_mismatch > 0:
        print(f"  RESULT: NAMING MISMATCH DETECTED")
        print(f"  {blob_name_mismatch} blob names differ between computed and Azure SQL.")
        print(f"  Review mismatches above before enabling the sync daemon.")
    else:
        print(f"  RESULT: INCONCLUSIVE (no Azure SQL matches to compare)")
    print(f"{'='*70}\n")


def write_csv_report(results: list[VerifyResult], output_path: str):
    """Write detailed verification results to CSV."""
    with open(output_path, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow([
            "doc_id", "doc_version", "content_id", "filename", "extension",
            "computed_row_key", "computed_partition_key", "computed_blob_name",
            "computed_content_path", "content_file_exists",
            "azure_row_exists", "azure_blob_name", "blob_name_matches",
            "blob_exists", "errors",
        ])
        for r in results:
            writer.writerow([
                r.doc_id, r.doc_version, r.content_id, r.filename, r.extension,
                r.computed_row_key, r.computed_partition_key, r.computed_blob_name,
                r.computed_content_path, r.content_file_exists,
                r.azure_row_exists, r.azure_blob_name, r.blob_name_matches,
                r.blob_exists, "; ".join(r.errors) if r.errors else "",
            ])
    logger.info("CSV report written to %s", output_path)


def main():
    parser = argparse.ArgumentParser(
        description="Verify sync daemon naming conventions against live Azure data"
    )
    parser.add_argument("--sample", type=int, default=100,
                        help="Number of documents to sample (default: 100)")
    parser.add_argument("--doc-id", type=int, default=None,
                        help="Verify a specific document ID")
    parser.add_argument("--output", "-o", type=str, default=None,
                        help="Write CSV report to this path")
    parser.add_argument("--skip-blob-check", action="store_true",
                        help="Skip Azure Blob exists() checks (faster)")
    parser.add_argument("--skip-sql-check", action="store_true",
                        help="Skip Azure SQL lookup (only needs corporate DB + Key Vault)")
    parser.add_argument("--skip-content-check", action="store_true",
                        help="Skip ContentStore file accessibility check")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    cfg = Config()
    cfg.load_secrets()

    results = verify_documents(
        cfg,
        sample_size=args.sample,
        doc_id=args.doc_id,
        check_blob=not args.skip_blob_check,
        check_sql=not args.skip_sql_check,
        check_content=not args.skip_content_check,
    )

    print_report(results)

    if args.output:
        write_csv_report(results, args.output)

    # Exit code: 1 if mismatches found
    mismatches = sum(1 for r in results if r.blob_name_matches is False)
    sys.exit(1 if mismatches > 0 else 0)


if __name__ == "__main__":
    main()
