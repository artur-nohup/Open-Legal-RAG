# Sync Daemon

The sync daemon keeps Azure SQL in sync with the corporate DMS database (`REDACTED`). It runs on the VPN gateway VM (`REDACTED`) as a systemd service, bridging the corporate network (via OpenVPN tunnel) with Azure services (via managed identity).

New and changed documents flow through this daemon into the `document_metadata_all` table in Azure SQL, which feeds the downstream extraction/chunking/embedding/indexing pipeline.

## Architecture

```
Corporate DB (REDACTED)        Azure SQL (document_metadata_all)
  tblDocument + tblDocVersion        row_key, title, filename, ...
         |                                    ^
         | pymssql (VPN tunnel)               | pyodbc (managed identity)
         v                                    |
   +----------------------------------------------+
   |           sync daemon (Python)                |
   |                                               |
   |  Phase 1: POLL       Phase 2: PUSH            |
   |  corporate DB  -->  SQLite  -->  Azure SQL    |
   |                         +-->  Blob Storage    |
   +----------------------------------------------+
         |                           ^
         | CIFS/SMB (ContentStore)   | Azure Blob SDK
         v                           |
   /mnt/dms/ContentStore       REDACTED/documents
```

The daemon uses a **two-phase design** so the corporate database is polled on a fixed schedule regardless of Azure availability. If Azure is temporarily unreachable, changes accumulate in the local SQLite buffer and are pushed once connectivity returns.

### Phase 1 -- Poll (every 5 minutes)

Queries the corporate DB using two independent watermarks:

1. **Version watermark** (`hwm_version_date`): New documents and new versions via `tblDocVersion.CreateDate`.
2. **Modify watermark** (`hwm_modify_date`): Metadata-only changes (title, tray, dossier) via `tblDocument.ModifyDate`.

Both watermarks include a `doc_id` tiebreaker to guarantee progress when many rows share the same timestamp. Changes are buffered in a local SQLite database (`/opt/sync/state.db`) as `pending_changes` rows.

### Phase 2 -- Push (conditional)

Triggered when either condition is met:
- 50 or more pending docs accumulated, **or**
- The oldest pending doc is older than 15 minutes.

Push executes in two steps:

1. **Blob sync**: Upload document files from the SMB-mounted ContentStore to Azure Blob Storage (`REDACTED/documents`). Each file is deduplication-checked via `blob_client.exists()`. File reads are bounded by a 30-second `SIGALRM` timeout to survive VPN drops.
2. **SQL MERGE**: Batch upsert into `document_metadata_all` and `document_system_state` via a temp table and `MERGE` statement. If `ENABLE_SYNC_RULES` is set, `sp_sync_all_rules` is called afterward to evaluate pipeline rules for newly synced documents.

> **Important**: The daemon writes directly to `document_metadata_all` (the base table), not the `document_metadata` view. The view filters to `is_active = 1` and is used by all other consumers. See migration 031 for details.

### Reconciliation

The `--reconcile` mode performs a full scan of both databases to find gaps:

- **Missing**: Document exists in the corporate DB but not in Azure SQL.
- **Outdated**: Document exists in both but the corporate DB has a newer version or more recent metadata.

Gap IDs are checkpointed in a `reconcile_gaps` SQLite table for crash recovery. Metadata is fetched in batches, buffered as `pending_changes`, and pushed through the normal blob-sync and MERGE pipeline.

A daily reconciliation runs at 03:00 CET via a systemd timer (`doc-sync-reconcile.timer`) with up to 5 minutes of random delay.

## File Structure

```
applications/sync-daemon/
  doc_sync/
    __init__.py
    main.py            Entry point, CLI argument parsing, poll/push loop
    config.py           Environment variables and Key Vault secret loading
    corporate_db.py     Queries against the corporate SQL Server (pymssql)
    blob_sync.py        SMB ContentStore -> Azure Blob uploads with dedup
    azure_sync.py       Azure SQL MERGE, system state upsert, rule trigger
    state.py            SQLite state: watermarks, pending_changes, sync_log
    content_store.py    Hex-sharded ContentStore path resolution
    verify.py           Cross-checks naming conventions against live data
    sentry.py           Sentry SDK initialization and metric helpers
  requirements.txt
  install.sh            Deployment script (called by sync-update on VM)
  doc-sync.service      systemd unit: continuous daemon
  doc-sync-reconcile.service   systemd unit: one-shot reconciliation
  doc-sync-reconcile.timer     systemd timer: daily at 03:00 CET
```

## Configuration

### Environment Variables

| Variable | Default | Description |
|---|---|---|
| `STATE_DB_PATH` | `/opt/sync/state.db` | SQLite state database path |
| `LOCK_FILE` | `/opt/sync/sync.lock` | Exclusive lock file path |
| `SMB_MOUNT` | `/mnt/dms` | Corporate DMS CIFS mount point |
| `KEY_VAULT_NAME` | `REDACTED` | Azure Key Vault for secrets |
| `BLOB_STORAGE_ACCOUNT` | `REDACTED` | Azure Blob Storage account |
| `BLOB_CONTAINER` | `documents` | Blob container name |
| `AZURE_SQL_SERVER` | `REDACTED.database.windows.net` | Azure SQL FQDN |
| `AZURE_SQL_DATABASE` | `datamanager` | Azure SQL database |
| `CORP_SQL_DATABASE` | `REDACTED` | Corporate SQL database |
| `POLL_INTERVAL_SECONDS` | `300` | Seconds between poll cycles |
| `PUSH_THRESHOLD_DOCS` | `50` | Minimum pending docs to trigger push |
| `PUSH_THRESHOLD_AGE_MINUTES` | `15` | Maximum age (minutes) of oldest pending doc before push |
| `BATCH_SIZE` | `500` | Rows per poll/push batch |
| `DRY_RUN` | *(empty)* | Set to `1`/`true` to poll without pushing |
| `ENABLE_SYNC_RULES` | *(empty)* | Set to `1`/`true` to call `sp_sync_all_rules` after MERGE |
| `SMB_SHARE` | `//REDACTED/DMS/ContentStore` | Corporate SMB share path |
| `SMB_CREDENTIALS_FILE` | `/etc/smb/credentials` | SMB credentials file |

### Sentry (optional)

| Variable | Default | Description |
|---|---|---|
| `SENTRY_DSN` | *(empty)* | Sentry DSN; leave unset to disable |
| `SENTRY_ENVIRONMENT` | `dev` | Sentry environment tag |
| `SENTRY_RELEASE` | `unknown` | Sentry release tag |
| `SENTRY_TRACES_SAMPLE_RATE` | `1.0` | Trace sampling rate (0.0--1.0) |
| `SENTRY_BREADCRUMB_LEVEL` | `INFO` | Minimum log level for breadcrumbs |
| `SENTRY_EVENT_LEVEL` | `ERROR` | Minimum log level for Sentry events |

Sentry environment variables are loaded from `/etc/sync-daemon/sentry.env` (optional, via `EnvironmentFile=-`).

### Secrets from Key Vault

Corporate database credentials are fetched at startup from Azure Key Vault via the VM's managed identity:

- `sql-corp-host` -- Corporate SQL Server hostname
- `sql-corp-port` -- Corporate SQL Server port
- `sql-corp-user` -- SQL login username
- `sql-corp-password` -- SQL login password

Azure SQL uses managed identity (no password). The Azure AD token is cached for 50 minutes.

## Deployment

The daemon runs on the VPN gateway VM (`REDACTED`) under the `sync` user. System packages, ODBC driver, the Python venv, and the SMB fstab entry are provisioned by cloud-init in the Terraform VPN gateway module -- not by this application.

### Automated deployment

The GitHub Actions workflow (`.github/workflows/deploy-sync-daemon.yml`) triggers on pushes to `main` that modify `applications/sync-daemon/**`:

1. Creates a tarball of the application code.
2. Uploads to `REDACTED/sync-daemon/sync-daemon-latest.tar.gz` (plus a SHA-versioned copy for rollback).
3. Invokes `sync-update` on the VM via `az vm run-command`, which downloads the tarball and runs `install.sh`.

`install.sh` stops the service, extracts the code to `/opt/sync`, installs pip dependencies into the existing venv, copies the systemd unit file, and restarts the service.

### Manual operation

```bash
ssh REDACTED

# Service status
sudo systemctl status doc-sync

# SQLite state summary
sudo bash /opt/sync/install.sh --status

# Run modes
sudo -u sync /opt/sync/venv/bin/python -m doc_sync.main              # continuous daemon
sudo -u sync /opt/sync/venv/bin/python -m doc_sync.main --once       # single poll+push cycle
sudo -u sync /opt/sync/venv/bin/python -m doc_sync.main --dry-run    # poll only, no push
sudo -u sync /opt/sync/venv/bin/python -m doc_sync.main --init       # initialize watermarks from Azure SQL
sudo -u sync /opt/sync/venv/bin/python -m doc_sync.main --reconcile  # full reconciliation
sudo -u sync /opt/sync/venv/bin/python -m doc_sync.main --reconcile --dry-run  # report gaps only

# Verification tool
sudo -u sync /opt/sync/venv/bin/python -m doc_sync.verify            # sample 100 docs
sudo -u sync /opt/sync/venv/bin/python -m doc_sync.verify --doc-id N # check specific doc
```

### Systemd units

| Unit | Type | Purpose |
|---|---|---|
| `doc-sync.service` | `simple` | Continuous daemon: poll every 5 min, push when thresholds met. Restarts on failure after 30s. Memory capped at 512 MB. |
| `doc-sync-reconcile.service` | `oneshot` | Full reconciliation run. 1-hour timeout. |
| `doc-sync-reconcile.timer` | timer | Fires `doc-sync-reconcile.service` daily at 03:00 CET with up to 5 min random delay. Persistent (catches up after downtime). |

Both service units run under the `sync` user with systemd hardening (`ProtectSystem=strict`, `NoNewPrivileges=yes`, write access limited to `/opt/sync`, `/mnt/dms`, `/tmp`).

## Error Handling

The daemon distinguishes permanent errors (never retried) from transient errors (retried next cycle):

| Error | Tracking | Behavior |
|---|---|---|
| ContentStore file missing | `blob_error = 'file_missing'` | Not retried for blob upload. Metadata is still pushed to Azure SQL with `blob_exists = 0`. |
| MERGE row failure | `meta_error = 'merge_failed'` | Not retried. Purged from `pending_changes`. |
| Blob upload failure (network/timeout) | Row stays `blob_synced = 0` | Retried on the next push cycle. |
| Batch MERGE failure | Falls back to single-row MERGEs | Each row is tried individually; bad rows are isolated and marked `merge_failed`. |
| SMB mount unresponsive | Blob phase skipped | `check_smb_mount()` uses a 10-second `SIGALRM`; if it times out, blob sync is skipped but metadata push still proceeds. |

An exclusive file lock (`fcntl.flock`) prevents concurrent daemon instances. The lock is released by the kernel on process exit, so a stale lock file after `SIGKILL` does not block the next restart.

## Data Flow in the Pipeline

The sync daemon is the entry point for all document data in the pipeline:

```
Corporate DB
    |
    v
sync-daemon  -->  document_metadata_all  (base table)
    |                     |
    v                     v
REDACTED/        document_metadata    (view: is_active = 1)
 documents               |
                          v
                   pipeline rules (sp_sync_all_rules)
                          |
                          v
                   document_step_state --> pipeline_queue
                          |
                          v
                   extraction -> field_extraction -> chunking -> embedding -> indexing
```

When the daemon MERGEs rows into `document_metadata_all`, it also upserts `document_system_state` (setting `first_seen_at` and `last_synced_at`), and sets `blob_exists` based on the blob upload outcome. If `ENABLE_SYNC_RULES` is set, `sp_sync_all_rules` is called to evaluate pipeline rules, which may enqueue the document for extraction and downstream processing.

## Dependencies

From `requirements.txt`:

- `pymssql>=2.2.11` -- Corporate SQL Server access (via VPN tunnel)
- `pyodbc>=5.1.0` -- Azure SQL access (via managed identity token)
- `azure-storage-blob>=12.19.0` -- Blob Storage uploads
- `azure-identity>=1.15.0` -- Managed identity credential for Blob Storage
- `sentry-sdk>=2.44.0` -- Error tracking and metrics (optional, requires `SENTRY_DSN`)

System-level dependencies (installed by cloud-init, not by this application):

- ODBC Driver 18 for SQL Server
- Python 3.x with venv
- CIFS mount utilities for the SMB ContentStore
