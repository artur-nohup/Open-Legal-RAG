# Data Manager

Tooling and SQL migration scripts used during the early build-out of the Open Legal RAG document processing pipeline. This directory contains a one-time data migration utility and the historical sequence of SQL migrations that established the pipeline's schema before it was consolidated into the Terraform-managed migration path.

## Current Status

**These scripts are historical.** Active database migrations now live in
`infrastructure/modules/mssql/migrations/` (starting at `001_create_document_metadata.sql`) and are applied through the standard Terraform deployment workflow. The scripts here served their purpose during initial development and remain in the repository as a reference for how the pipeline schema evolved.

## Directory Contents

```
scripts/
  migrate_table_to_mssql.py       # One-time Azure Table Storage -> Azure SQL migration
  requirements.txt                # Python dependencies for the migration script
  002_add_doc_base_key.sql        # Document version grouping key
  003_add_doc_version_num.sql     # Numeric version ordering
  004_unified_pipeline_schema.sql # Per-step state machine (should/done/error)
  005_embedding_pipeline.sql      # Embedding step addition
  006_field_extraction_pipeline.sql # Field extraction step and stop conditions
  007_modular_pipeline.sql        # Full modular DAG-driven pipeline rewrite
  008_anonymisation_step.sql      # Anonymisation step registration
  009_indexing_step.sql           # Elasticsearch indexing step registration
  009_anonymisation_v2_chunking_dep.sql # Soften chunking dependency for anonymisation
```

## Python Migration Script

### `migrate_table_to_mssql.py`

A one-time utility that migrated the `DocumentMetadata` dataset from Azure Table Storage into Azure SQL Database. It runs four phases:

1. **Connect** to the source Azure Table Storage account.
2. **Discover schema** by sampling up to N entities, mapping Azure Table EDM types to SQL Server column types (`str` -> `NVARCHAR(MAX)`, `int` -> `BIGINT`, `datetime` -> `DATETIMEOFFSET`, etc.).
3. **Create the SQL table** with system columns (`partition_key`, `row_key`, `timestamp`) plus all discovered properties, primary-keyed on `row_key`.
4. **Batch-insert** all entities using `WHERE NOT EXISTS` conflict handling.

### Usage

```bash
# With a connection string
python scripts/migrate_table_to_mssql.py \
    --table-conn-str "DefaultEndpointsProtocol=https;AccountName=REDACTED;..." \
    --table-name DocumentMetadata \
    --sql-host REDACTED.database.windows.net \
    --sql-db datamanager \
    --sql-user REDACTED \
    --sql-password "..."

# With DefaultAzureCredential (Entra ID)
python scripts/migrate_table_to_mssql.py \
    --table-account REDACTED \
    --table-name DocumentMetadata \
    --sql-host REDACTED.database.windows.net \
    --sql-db datamanager \
    --sql-user REDACTED \
    --sql-password "..."
```

### Options

| Flag | Default | Description |
|---|---|---|
| `--table-conn-str` | -- | Azure Storage connection string (mutually exclusive with `--table-account`) |
| `--table-account` | -- | Storage account name; uses `DefaultAzureCredential` |
| `--table-name` | `DocumentMetadata` | Source Azure Table name |
| `--sql-host` | required | SQL Server FQDN |
| `--sql-port` | `1433` | SQL Server port |
| `--sql-db` | required | Target database name |
| `--sql-user` | `REDACTED` | SQL Server username |
| `--sql-password` | required | SQL Server password |
| `--sql-table` | `document_metadata` | Target table name |
| `--sample-size` | `2000` | Number of entities sampled for schema discovery |
| `--batch-size` | `1000` | Rows per INSERT batch |
| `--drop-existing` | `false` | Drop the target table before creating it |

### Dependencies

Install before running:

```bash
pip install -r scripts/requirements.txt
```

Requires:
- `azure-data-tables >= 12.4.0`
- `azure-identity >= 1.15.0`
- `pyodbc >= 5.1.0`

The machine must also have the ODBC Driver 18 for SQL Server installed.

## SQL Migration Scripts

These scripts were applied in sequence to the `datamanager` database using `sqlcmd`. They are all idempotent (guarded by `IF NOT EXISTS` checks) and can be run manually:

```bash
sqlcmd -S REDACTED.database.windows.net \
       -d datamanager -U REDACTED -P '...' \
       -i scripts/NNN_migration_name.sql
```

### Migration Summary

**002 -- `add_doc_base_key`**: Added a persisted computed column `doc_base_key` that strips the `_vN` version suffix from `row_key`, enabling documents to be grouped by their base identity. Created a covering index for the latest-version filter. Cleaned up duplicate indexes.

**003 -- `add_doc_version_num`**: Added `doc_version_num` as a persisted `TRY_CAST(doc_version AS INT)` column to fix string-based version ordering (where "9" sorts after "20"). Rebuilt the version index to use the numeric column.

**004 -- `unified_pipeline_schema`**: Introduced the per-step state machine pattern with `{step}_should`, `{step}_done`, and `{step}_error` columns on `document_metadata`. Created the `document_chunks` output table, `chunking_queue` staging table, and the unified `trg_pipeline_enqueue` trigger. Migrated data from the legacy `extraction_status` column, then dropped it. The trigger detected state transitions and enqueued documents to per-step staging tables, with a best-effort HTTP POST to the bridge function.

**005 -- `embedding_pipeline`**: Extended the state machine with `embedding_should`/`embedding_done`/`embedding_error` columns. Added the `document_embeddings` output table and `embedding_queue` staging table. Updated the trigger to handle the embedding step, gated on `chunking_done = 1`.

**006 -- `field_extraction_pipeline`**: Added the field extraction step between extraction and chunking. Introduced `field_extraction_stopped` (a stop-condition flag that prevents downstream processing) and `field_extraction_config` (per-document step configuration). Updated the chunking gate to optionally wait for field extraction completion.

**007 -- `modular_pipeline`**: Complete rewrite to a fully generic, DAG-driven pipeline. Replaced all per-step columns and per-step tables with:

| Table | Purpose |
|---|---|
| `pipeline_steps` | Step registry (id, queue name, display order) |
| `pipeline_step_dependencies` | DAG edges with hard/soft dependency flag |
| `pipeline_rules` | Rule definitions with JSON conditions |
| `pipeline_rule_steps` | Per-rule step activation and configuration |
| `document_step_state` | Per-document, per-step state machine |
| `pipeline_queue` | Unified staging table |
| `document_step_outputs` | Unified output table |

Also created `fn_build_condition_sql` (dynamic WHERE clause builder supporting 20+ operators including equality, LIKE, IN, regex, null checks, and comparison) and `sp_apply_rule` (applies a rule by parsing its `conditions_json`, matching documents, and MERGEing into `document_step_state`). Dropped all legacy per-step infrastructure.

**008 -- `anonymisation_step`**: Registered the `anonymisation` step with a hard dependency on `extraction` and a soft dependency on `chunking`. Added a soft dependency from `embedding` to `anonymisation`.

**009 -- `indexing_step`**: Registered the `indexing` step (Elasticsearch) with a hard dependency on `embedding` and soft dependencies on `field_extraction` and `anonymisation`.

**009 -- `anonymisation_v2_chunking_dep`**: Changed the `anonymisation -> chunking` dependency from hard to soft, allowing anonymisation to proceed with raw extracted text when chunking is not requested.

### Final Pipeline DAG

After all migrations, the pipeline dependency graph is:

```
extraction
    |
    +--[hard]--> field_extraction
    |                |
    +--[hard]--> chunking --[soft]--> field_extraction
    |                |
    +--[hard]--> anonymisation --[soft]--> chunking
    |
    +--[hard]--> embedding --[hard]--> chunking
                     |         +--[soft]--> anonymisation
                     |
                     +--[hard]--> indexing --[soft]--> field_extraction
                                            +--[soft]--> anonymisation
```

All arrows point from dependency to dependent (i.e., extraction must complete before field_extraction can start). Hard dependencies block execution; soft dependencies only block if the step was explicitly requested for that document.
