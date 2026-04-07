# Operational Scripts

One-off and maintenance scripts for the Open Legal RAG pipeline. These are meant to be run manually from a developer workstation, not as part of automated deployments.

## Prerequisites (all scripts)

- Logged in via `az login` (scripts use `DefaultAzureCredential`)
- Your local IP added to the relevant Azure resource firewalls (storage account, SQL server)

## Scripts

### `bulk_set_skip.py`

Bulk-sets the `indx_delete=true` metadata flag on every blob in `REDACTED/documents`. The Azure AI Search indexer's soft-delete policy picks up this flag and removes the corresponding documents from the index.

Also cleans up legacy metadata keys (`AzureSearch_Skip`, `ShouldIndex`) if present. Blobs that already have the correct metadata state are skipped.

Runs asynchronously with up to 500 concurrent blob operations.

```bash
python applications/scripts/bulk_set_skip.py
```

**Dependencies:** `azure-identity`, `azure-storage-blob`

---

### `check_blob_exists.py`

Reconciles blob existence between Azure Blob Storage and the `document_system_state` SQL table. Uses a set-difference approach:

1. Lists all blobs in the storage container (single paged API call).
2. Queries all `(row_key, blob_url)` pairs from the `document_metadata` view.
3. Parses blob paths and diffs against the storage listing.
4. Batch-updates `document_system_state.blob_exists` (1 or 0) using temp-table MERGE statements to stay within SQL Server's parameter limits.

```bash
export SQL_CONNECTION_STRING="Server=tcp:REDACTED.database.windows.net,1433;Database=datamanager;User ID=REDACTED;Password=...;Encrypt=true"
python applications/scripts/check_blob_exists.py
```

| Variable | Required | Default | Description |
|---|---|---|---|
| `SQL_CONNECTION_STRING` | Yes | -- | ADO.NET-style connection string for the pipeline database |
| `BLOB_STORAGE_ACCOUNT_NAME` | No | `REDACTED` | Storage account to list blobs from |

**Dependencies:** `azure-identity`, `azure-storage-blob`, `pyodbc`, and `applications/shared/pipeline_common.py` (for `get_odbc_connection_string`)
