#!/usr/bin/env python3
"""
Migrate Azure Table Storage (DocumentMetadata) → Azure SQL Database.

Reads all entities from an Azure Table, discovers the schema dynamically,
creates a matching SQL Server table, and batch-inserts all rows.

Usage:
    python migrate_table_to_mssql.py \
        --table-conn-str "DefaultEndpointsProtocol=https;AccountName=REDACTED;..." \
        --table-name DocumentMetadata \
        --sql-host REDACTED.database.windows.net \
        --sql-db datamanager \
        --sql-user REDACTED \
        --sql-password "YourPassword"

Or with DefaultAzureCredential:
    python migrate_table_to_mssql.py \
        --table-account REDACTED \
        --table-name DocumentMetadata \
        --sql-host REDACTED.database.windows.net \
        --sql-db datamanager \
        --sql-user REDACTED \
        --sql-password "YourPassword"
"""

import argparse
import sys
import time
from datetime import datetime
from collections import OrderedDict

from azure.data.tables import TableServiceClient, TableClient
from azure.identity import DefaultAzureCredential
import pyodbc


# ---------------------------------------------------------------------------
# Type mapping: Azure Table EDM types → SQL Server types
# ---------------------------------------------------------------------------
AZURE_TYPE_TO_SQL = {
    str: "NVARCHAR(MAX)",
    int: "BIGINT",
    float: "FLOAT",
    bool: "BIT",
    datetime: "DATETIMEOFFSET",
    bytes: "VARBINARY(MAX)",
    bytearray: "VARBINARY(MAX)",
}

SYSTEM_PROPERTIES = {"PartitionKey", "RowKey", "Timestamp", "odata.etag"}


def sql_type_for(value):
    """Return a SQL Server type string for a Python value."""
    for py_type, sql_type in AZURE_TYPE_TO_SQL.items():
        if isinstance(value, py_type):
            return sql_type
    return "NVARCHAR(MAX)"


# ---------------------------------------------------------------------------
# Phase 1: Discover schema by sampling entities
# ---------------------------------------------------------------------------
def discover_schema(table_client: TableClient, sample_size: int = 1000):
    """
    Read up to *sample_size* entities and collect every property name + type.
    Returns an OrderedDict { column_name: sql_type }.
    """
    schema = OrderedDict()
    count = 0
    for entity in table_client.list_entities():
        for key, value in entity.items():
            if key in SYSTEM_PROPERTIES or key.startswith("odata."):
                continue
            if value is None:
                continue
            if key not in schema:
                schema[key] = sql_type_for(value)
        count += 1
        if count >= sample_size:
            break

    print(f"  Sampled {count} entities, discovered {len(schema)} custom properties")
    return schema


# ---------------------------------------------------------------------------
# Phase 2: Create SQL Server table
# ---------------------------------------------------------------------------
def create_sql_table(cursor, table_name: str, schema: OrderedDict):
    """
    CREATE TABLE with system columns + all discovered properties.
    Uses IF NOT EXISTS pattern for T-SQL.
    """
    columns = [
        "partition_key NVARCHAR(500) NOT NULL",
        "row_key NVARCHAR(500) NOT NULL",
        "[timestamp] DATETIMEOFFSET",
    ]
    for col_name, sql_type in schema.items():
        safe_name = sanitize_column_name(col_name)
        columns.append(f"{safe_name} {sql_type}")

    columns.append("CONSTRAINT PK_{0} PRIMARY KEY (row_key)".format(table_name))

    col_defs = ",\n  ".join(columns)
    ddl = (
        f"IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = '{table_name}')\n"
        f"BEGIN\n"
        f"  CREATE TABLE {table_name} (\n  {col_defs}\n  );\n"
        f"END;"
    )
    cursor.execute(ddl)

    # Create index on partition_key for common query patterns
    cursor.execute(
        f"IF NOT EXISTS (SELECT * FROM sys.indexes WHERE name = 'idx_{table_name}_partition_key')\n"
        f"  CREATE INDEX idx_{table_name}_partition_key ON {table_name} (partition_key);"
    )
    print(f"  Created table '{table_name}' with {len(columns) - 1} columns")


def sanitize_column_name(name: str) -> str:
    """Make a column name safe for SQL Server (lowercase, replace spaces/special chars)."""
    safe = name.lower().replace(" ", "_").replace("-", "_").replace(".", "_")
    # Bracket-quote if it starts with a digit or is a reserved word
    if safe[0].isdigit() or safe in {"timestamp", "order", "group", "user", "table", "key", "index"}:
        return f"[{safe}]"
    return safe


# ---------------------------------------------------------------------------
# Phase 3: Batch migrate all entities
# ---------------------------------------------------------------------------
def migrate_entities(table_client: TableClient, cursor, sql_table: str, schema: OrderedDict, batch_size: int = 1000):
    """
    Read all entities from Azure Table and batch-insert into SQL Server.
    Uses WHERE NOT EXISTS for conflict handling.
    Returns (total_migrated, error_count).
    """
    # Build column list and INSERT statement
    system_cols = ["partition_key", "row_key", "[timestamp]"]
    custom_cols = [sanitize_column_name(c) for c in schema.keys()]
    all_cols = system_cols + custom_cols
    placeholders = ", ".join(["?"] * len(all_cols))

    insert_sql = (
        f"INSERT INTO {sql_table} ({', '.join(all_cols)}) "
        f"SELECT {placeholders} "
        f"WHERE NOT EXISTS (SELECT 1 FROM {sql_table} WHERE row_key = ?)"
    )

    batch = []
    total = 0
    errors = 0

    for entity in table_client.list_entities():
        try:
            row = [
                entity.get("PartitionKey"),
                entity.get("RowKey"),
                entity.get("Timestamp"),
            ]
            for col_name in schema.keys():
                row.append(entity.get(col_name))

            # Append RowKey again for the WHERE NOT EXISTS check
            row.append(entity.get("RowKey"))
            batch.append(tuple(row))

            if len(batch) >= batch_size:
                cursor.executemany(insert_sql, batch)
                total += len(batch)
                batch.clear()
                print(f"  Migrated {total} rows...", end="\r")
        except Exception as e:
            errors += 1
            if errors <= 10:
                print(f"  Error on entity {entity.get('RowKey', '?')}: {e}")

    # Flush remaining
    if batch:
        cursor.executemany(insert_sql, batch)
        total += len(batch)

    print(f"\n  Migration complete: {total} rows inserted, {errors} errors")
    return total, errors


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="Migrate Azure Table → Azure SQL Database")

    # Azure Table source
    table_group = parser.add_mutually_exclusive_group(required=True)
    table_group.add_argument("--table-conn-str", help="Azure Storage connection string")
    table_group.add_argument("--table-account", help="Storage account name (uses DefaultAzureCredential)")
    parser.add_argument("--table-name", default="DocumentMetadata", help="Azure Table name")

    # SQL Server target
    parser.add_argument("--sql-host", required=True, help="SQL Server host (FQDN)")
    parser.add_argument("--sql-port", type=int, default=1433)
    parser.add_argument("--sql-db", required=True, help="SQL Server database name")
    parser.add_argument("--sql-user", default="REDACTED")
    parser.add_argument("--sql-password", required=True, help="SQL Server password")
    parser.add_argument("--sql-table", default="document_metadata", help="Target table name in SQL Server")

    # Options
    parser.add_argument("--sample-size", type=int, default=2000, help="Entities to sample for schema discovery")
    parser.add_argument("--batch-size", type=int, default=1000, help="Rows per INSERT batch")
    parser.add_argument("--drop-existing", action="store_true", help="Drop target table if it exists")

    args = parser.parse_args()

    # --- Connect to Azure Table ---
    print("[1/4] Connecting to Azure Table Storage...")
    if args.table_conn_str:
        table_service = TableServiceClient.from_connection_string(args.table_conn_str)
    else:
        credential = DefaultAzureCredential()
        table_service = TableServiceClient(
            endpoint=f"https://{args.table_account}.table.core.windows.net",
            credential=credential,
        )
    table_client = table_service.get_table_client(args.table_name)

    # --- Discover schema ---
    print(f"[2/4] Discovering schema from '{args.table_name}' (sampling {args.sample_size} entities)...")
    schema = discover_schema(table_client, args.sample_size)
    if not schema:
        print("  WARNING: No custom properties found. Only system columns will be created.")

    # --- Connect to SQL Server and create table ---
    print(f"[3/4] Connecting to SQL Server ({args.sql_host}/{args.sql_db})...")
    conn_str = (
        f"DRIVER={{ODBC Driver 18 for SQL Server}};"
        f"SERVER={args.sql_host},{args.sql_port};"
        f"DATABASE={args.sql_db};"
        f"UID={args.sql_user};"
        f"PWD={args.sql_password};"
        f"Encrypt=yes;"
        f"TrustServerCertificate=yes;"
        f"Connection Timeout=120;"
    )
    sql_conn = pyodbc.connect(conn_str)
    sql_conn.autocommit = False
    cursor = sql_conn.cursor()

    if args.drop_existing:
        cursor.execute(f"IF OBJECT_ID('{args.sql_table}', 'U') IS NOT NULL DROP TABLE {args.sql_table};")
        print(f"  Dropped existing table '{args.sql_table}'")

    create_sql_table(cursor, args.sql_table, schema)
    sql_conn.commit()

    # --- Migrate data ---
    print("[4/4] Migrating entities...")
    start = time.time()
    total, errors = migrate_entities(table_client, cursor, args.sql_table, schema, args.batch_size)
    sql_conn.commit()
    elapsed = time.time() - start

    # --- Report ---
    cursor.execute(f"SELECT COUNT(*) FROM {args.sql_table};")
    sql_count = cursor.fetchone()[0]

    print("\n" + "=" * 60)
    print(f"Migration Report")
    print(f"  Source table:  {args.table_name}")
    print(f"  Target table:  {args.sql_table}")
    print(f"  Rows inserted: {total}")
    print(f"  Rows in SQL:   {sql_count}")
    print(f"  Errors:        {errors}")
    print(f"  Time:          {elapsed:.1f}s")
    print("=" * 60)

    cursor.close()
    sql_conn.close()

    if errors > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
