# Rule Builder API -- Agent Reference Guide

This document describes every functionality available to an AI agent through the Rule Builder API. It covers data exploration, rule creation, pipeline orchestration, monitoring, versioning, and document inspection.

---

## Table of Contents

1. [How the System Works](#1-how-the-system-works)
2. [Agent Workflow (Step by Step)](#2-agent-workflow)
3. [Data Exploration](#3-data-exploration)
4. [Rule Management (CRUD)](#4-rule-management)
5. [Pipeline Steps and Configuration](#5-pipeline-steps-and-configuration)
6. [SQL WHERE Clause Guide](#6-sql-where-clause-guide)
7. [Syncing Rules to the Pipeline](#7-syncing-rules-to-the-pipeline)
8. [Monitoring and Validation](#8-monitoring-and-validation)
9. [Re-running Steps](#9-re-running-steps)
10. [Version History and Rollback](#10-version-history-and-rollback)
11. [Document Inspection](#11-document-inspection)
12. [Error Handling](#12-error-handling)
13. [Best Practices](#13-best-practices)
14. [Complete API Reference Table](#14-complete-api-reference-table)
15. [Type Definitions](#15-type-definitions)

---

## 1. How the System Works

The Rule System is the control plane for a document processing pipeline. A **rule** defines:
- **Which documents** to process (via a SQL WHERE clause against `document_metadata`).
- **Which pipeline steps** to run on those documents (extraction, chunking, embedding, etc.).
- **A priority** that determines which rule wins when multiple rules match the same document.

### Lifecycle

```
1. Explore data    -->  POST /api/rules/explore
2. Preview impact  -->  POST /api/rules/preview
3. Create rule     -->  POST /api/rules
4. Sync            -->  POST /api/rules/sync       (materialises the rule)
5. Monitor         -->  POST /api/rules/validate    (check progress)
```

**Creating or updating a rule does NOT automatically trigger processing.** You must call **sync** to apply rules to documents.

### The Pipeline DAG

Steps have declared dependencies. The system respects them automatically:

```
extraction
    |
    +---> field_extraction  (hard dep on extraction)
    |
    +---> chunking          (hard dep on extraction, soft dep on field_extraction)
              |
              +---> anonymisation  (hard dep on chunking)
              |
              +---> embedding      (hard dep on chunking)
                        |
                        +---> indexing  (hard dep on embedding,
                                        soft deps on field_extraction + anonymisation)
```

**Hard dependency**: The upstream step MUST complete before this step can run.
**Soft dependency**: If the upstream step is enabled for this document, wait for it. If not enabled, proceed without it.

### Priority

Priority is an integer (default 0). **Lower number = higher priority.** When two rules match the same document, the one with the lower priority number wins. Use gaps (0, 10, 20, ...) so you can insert rules later without renumbering.

---

## 2. Agent Workflow

Recommended step-by-step process for an agent building a rule:

### Step 1: Fetch the schema

```
GET /api/rules/schema
```

Returns a complete JSON object describing all available tables, columns, step configurations, examples, and the recommended workflow. This is the agent's primary reference.

### Step 2: Explore the data

```
POST /api/rules/explore
```

Run SQL queries to understand what documents exist, their extensions, dossiers, index statuses, and content. See [Data Exploration](#3-data-exploration).

### Step 3: Preview the rule

```
POST /api/rules/preview
```

Dry-run that shows how many documents match and what would be queued, without modifying anything.

### Step 4: Create the rule

```
POST /api/rules
```

### Step 5: Sync all rules

```
POST /api/rules/sync
```

Evaluates all active rules against all documents and materialises the pipeline state.

Ready work is enqueued automatically after sync. No manual wake call is needed.

### Step 6: Monitor progress

```
POST /api/rules/validate
```

Check per-step progress counts for a specific rule.

---

## 3. Data Exploration

### 3.1 Schema Discovery

```
GET /api/rules/schema
```

Returns the complete schema documentation as JSON, including:
- All auto-joined tables and their columns
- All pipeline step configurations
- Ambiguous column warnings
- WHERE clause examples
- Full-text search syntax
- A complete workflow guide

### 3.2 Exploratory SQL Queries

```
POST /api/rules/explore
Content-Type: application/json
```

Two query modes:

#### Mode A: Full SQL

Write a complete SELECT query. Must start with `SELECT`.

```json
{
  "sql": "SELECT extension, COUNT(*) AS cnt FROM document_metadata dm GROUP BY extension ORDER BY cnt DESC"
}
```

#### Mode B: Auto-JOIN Fragments

Provide query parts; the system builds the full query with all tables auto-joined.

```json
{
  "select": "dm.row_key, dm.filename, eo.content_length",
  "where": "extension = '.pdf' AND eo.content_length > 1000",
  "group_by": null,
  "order_by": "eo.content_length DESC",
  "limit": 50
}
```

**Response:**

```json
{
  "columns": ["row_key", "filename", "content_length"],
  "rows": [...],
  "row_count": 50,
  "truncated": false,
  "generated_sql": "SELECT TOP 50 ..."
}
```

**Limits:** Maximum 1000 rows per query. Default limit is 100. All queries execute under the restricted `rule_validator` user (SELECT-only).

#### Auto-Joined Tables

All queries in auto-JOIN mode automatically join these tables via LEFT JOIN on `row_key`:

| Alias | Table | Description |
|-------|-------|-------------|
| `dm` | `document_metadata` | Source document metadata (base table) |
| `sys` | `document_system_state` | Pipeline system state (index_status, timestamps) |
| `eo` | `extraction_outputs` | Text extraction results |
| `feo` | `field_extraction_outputs` | LLM-extracted structured fields |
| `cr` | `chunking_runs` | Chunking metadata (chunk count, mode) |
| `er` | `embedding_runs` | Embedding metadata (model, dimensions) |
| `ar` | `anonymisation_runs` | Anonymisation metadata (entity counts) |
| `io` | `indexing_outputs` | Elasticsearch indexing results |

#### Useful Exploration Queries

**List file extensions:**
```json
{ "sql": "SELECT extension, COUNT(*) AS cnt FROM document_metadata dm GROUP BY extension ORDER BY cnt DESC" }
```

**Check index status distribution:**
```json
{ "sql": "SELECT sys.index_status, COUNT(*) AS cnt FROM document_metadata dm LEFT JOIN document_system_state sys ON sys.row_key = dm.row_key GROUP BY sys.index_status" }
```

**Sample documents with extracted text:**
```json
{ "sql": "SELECT TOP 5 dm.row_key, dm.filename, dm.extension, eo.content_length FROM document_metadata dm LEFT JOIN extraction_outputs eo ON eo.row_key = dm.row_key WHERE eo.extracted_text IS NOT NULL" }
```

**Full-text keyword search:**
```json
{ "sql": "SELECT TOP 10 dm.row_key, dm.filename, eo.content_length FROM document_metadata dm JOIN extraction_outputs eo ON eo.row_key = dm.row_key WHERE CONTAINS(eo.extracted_text, 'huurovereenkomst')" }
```

**Documents with many chunks:**
```json
{
  "select": "dm.row_key, dm.filename, cr.chunk_count, cr.chunking_mode",
  "where": "cr.chunk_count > 50",
  "order_by": "cr.chunk_count DESC",
  "limit": 20
}
```

**Documents where field extraction was stopped:**
```json
{
  "select": "dm.row_key, dm.filename, feo.stop_field, feo.stop_value",
  "where": "feo.stopped = 1"
}
```

### 3.3 Manual-Join Tables (1:N)

Some tables are 1:N (one document has many chunks/embeddings). These are NOT auto-joined. Use `EXISTS` subqueries in full SQL mode:

| Table | Description |
|-------|-------------|
| `chunking_outputs` | Per-chunk content and metadata |
| `embedding_outputs` | Per-chunk embedding vectors |
| `anonymisation_outputs` | Per-chunk anonymised content |

**Example: Find documents with HEADER chunks:**
```json
{
  "sql": "SELECT dm.row_key, dm.filename FROM document_metadata dm WHERE EXISTS (SELECT 1 FROM chunking_outputs co WHERE co.row_key = dm.row_key AND co.chunk_type = 'HEADER')"
}
```

---

## 4. Rule Management

### 4.1 List All Rules

```
GET /api/rules
```

Returns all rules ordered by priority (ascending). Response: array of `Rule` objects.

### 4.2 Get a Single Rule

```
GET /api/rules/{ruleId}
```

Returns one `Rule` object. 404 if not found.

### 4.3 Create a Rule

```
POST /api/rules
Content-Type: application/json
```

**Required fields:**
- `name` (string): Non-empty name for the rule.
- `where_sql` (string): Valid SQL WHERE condition.
- `steps` (array): Non-empty array of step objects.

**Optional fields:**
- `description` (string): Defaults to `""`.
- `priority` (number): Defaults to `0`.
- `active` (boolean): Defaults to `true`.

**Example:**

```json
{
  "name": "Contract PDFs - full pipeline",
  "description": "Process all contract PDF documents",
  "where_sql": "extension = '.pdf' AND dossier_name LIKE '%contract%'",
  "priority": 10,
  "active": true,
  "steps": [
    { "step_id": "extraction", "step_config": null, "enabled": true },
    { "step_id": "field_extraction", "step_config": {
        "fields": [
          { "name": "contract_type", "data_type": "enum", "description": "Type of contract",
            "enum_options": [
              { "value": "lease", "description": "Lease agreement" },
              { "value": "service", "description": "Service contract" }
            ]
          },
          { "name": "effective_date", "data_type": "date", "description": "When the contract takes effect" }
        ],
        "max_input_chars": 8000
      }, "enabled": true },
    { "step_id": "chunking", "step_config": null, "enabled": true },
    { "step_id": "embedding", "step_config": { "chunk_types": ["CLAUSE", "BODY"] }, "enabled": true },
    { "step_id": "indexing", "step_config": {
        "index_name": "contracts-v1",
        "metadata_fields": [
          { "source": "dossier_name", "es_field": "dossier", "es_type": "keyword" },
          { "source": "create_date", "es_field": "created", "es_type": "date" }
        ],
        "include_field_extraction": true,
        "field_extraction_fields": ["contract_type", "effective_date"],
        "breadcrumb_separator": " > ",
        "chunk_types": ["CLAUSE", "BODY"]
      }, "enabled": true }
  ]
}
```

**Response (201):** The created `Rule` object with `id`, `version_num`, timestamps.

**Validation performed:**
1. Client-side SQL validation (forbidden patterns).
2. Server-side SQL validation (syntax + column references executed under restricted user).
3. Step array validation (non-empty, valid step IDs).
4. Chunk type validation (for embedding/anonymisation/indexing).
5. Field extraction config validation (if included).
6. Indexing config validation (if included).

### 4.4 Update a Rule

```
PUT /api/rules/{ruleId}
Content-Type: application/json
```

**Partial updates supported** -- only include fields you want to change.

```json
{ "priority": 5 }
```

```json
{ "where_sql": "extension IN ('.pdf', '.docx')" }
```

**Important behaviours:**
- If `steps` is provided, it **replaces** the entire steps array.
- If `where_sql` is provided, it undergoes full validation.
- Substantive changes (name, description, where_sql, priority, steps) create a new version.
- Toggling only `active` does NOT create a new version.

### 4.5 Delete a Rule

```
DELETE /api/rules/{ruleId}
```

**What happens:**
1. Deletes all `document_step_state` rows for this rule.
2. Deletes the rule (cascades to steps and versions).
3. Automatically runs a full sync.

**Response:**
```json
{
  "deleted": true,
  "sync_result": { "new_queued": 0, "already_done": 0, "cancelled": 42 }
}
```

Document outputs (`extraction_outputs`, `chunking_outputs`, etc.) are NOT deleted. Only the scheduling state is removed.

### 4.6 Get Rule Counts

```
GET /api/rules/counts
```

Returns a map of rule ID to matched document count:

```json
{
  "a1b2c3d4-...": 1500,
  "e5f6g7h8-...": 320
}
```

---

## 5. Pipeline Steps and Configuration

### Overview

| step_id | Display Name | Config Required | Chunk Filterable | Dependencies |
|---------|-------------|-----------------|-----------------|--------------|
| `extraction` | Extraction | No | No | None (root) |
| `field_extraction` | Field Extraction | Yes | No | extraction |
| `chunking` | Chunking | No | No | extraction |
| `anonymisation` | Anonymisation | No | Yes | chunking |
| `embedding` | Embedding | No | Yes | chunking |
| `indexing` | Indexing | Yes | Yes | embedding |

**Live step list:**
```
GET /api/pipeline-steps
```

### Step: extraction

Extracts raw text from documents (PDF, DOCX, etc.) using Tika. Always the first step.

```json
{ "step_id": "extraction", "step_config": null, "enabled": true }
```

No configuration needed.

### Step: field_extraction

Uses an LLM to extract structured fields from the extracted text. Runs after extraction.

**Config (required when enabled):**

```json
{
  "step_id": "field_extraction",
  "enabled": true,
  "step_config": {
    "fields": [
      {
        "name": "document_type",
        "data_type": "enum",
        "description": "Type of document",
        "enum_options": [
          { "value": "contract", "description": "Legal contract" },
          { "value": "letter", "description": "Correspondence" },
          { "value": "report", "description": "Report or analysis" }
        ]
      },
      {
        "name": "language",
        "data_type": "enum",
        "description": "Primary language of the document",
        "enum_options": [
          { "value": "nl", "description": "Dutch" },
          { "value": "de", "description": "German" },
          { "value": "en", "description": "English" }
        ],
        "stop_values": ["en"]
      },
      {
        "name": "effective_date",
        "data_type": "date",
        "description": "When the document takes effect"
      },
      {
        "name": "total_value",
        "data_type": "number",
        "description": "Total monetary value"
      },
      {
        "name": "is_confidential",
        "data_type": "boolean",
        "description": "Whether marked as confidential"
      },
      {
        "name": "party_name",
        "data_type": "string",
        "description": "Name of the contracting party",
        "stop_values": ["UNKNOWN", "N/A"]
      }
    ],
    "max_input_chars": 8000,
    "fixed_metadata": {
      "source_system": "rup"
    }
  }
}
```

**Field definition properties:**

| Property | Type | Required | Description |
|----------|------|----------|-------------|
| `name` | string | Yes | Field name (must be unique within the config, used as JSON key) |
| `data_type` | string | Yes | `"string"`, `"number"`, `"boolean"`, `"date"`, or `"enum"` |
| `description` | string | Yes | Description passed to the LLM to guide extraction |
| `enum_options` | array | Only if `data_type` is `"enum"` | Array of `{ value, description }` objects |
| `stop_values` | array | No | If the LLM extracts one of these values, the document is marked "stopped" and downstream steps are skipped |

**Other config properties:**

| Property | Type | Required | Description |
|----------|------|----------|-------------|
| `max_input_chars` | number | Yes | Max characters of extracted text sent to the LLM. Typical: 4000-16000. |
| `fixed_metadata` | object | No | Static key-value pairs attached to every extraction result. |

### Step: chunking

Splits extracted text into semantic chunks with types (CLAUSE, BODY, HEADING, etc.).

```json
{ "step_id": "chunking", "step_config": null, "enabled": true }
```

No configuration needed. Uses the system's default chunking mode (fixed or LLM-based).

### Step: anonymisation

Anonymises PII in chunks using regex + LLM. Runs after chunking.

```json
{ "step_id": "anonymisation", "step_config": null, "enabled": true }
```

Optional config:

```json
{
  "step_id": "anonymisation",
  "step_config": {
    "chunk_types": ["CLAUSE", "BODY", "PREAMBLE"],
    "mode": "parallel_generic",
    "parallel_workers": 4,
    "include_regex": true,
    "fuzzy_threshold": 85,
    "max_chunk_chars": 16000,
    "overlap_chars": 500,
    "llm_provider": "openai",
    "llm_model": "gpt-5-nano",
    "llm_api_key_env": "OPENAI_API_KEY",
    "reasoning_effort": "low"
  },
  "enabled": true
}
```

- `mode=document_ciphers` is the default current behavior with stable labels such as `COMPANY_A`.
- `mode=parallel_generic` processes chunks independently and replaces LLM-detected entities with generic labels such as `COMPANY`.
- `llm_provider` supports `azure`, `openai`, `qwen`, and `custom`.
- `llm_provider=custom` requires both `llm_endpoint` and `llm_model`.
- `temperature` is intentionally unsupported for anonymisation and is rejected by rule validation.

### Step: embedding

Generates vector embeddings for chunks using Voyage AI. Runs after chunking.

```json
{ "step_id": "embedding", "step_config": { "chunk_types": ["CLAUSE", "BODY"] }, "enabled": true }
```

Optional `chunk_types` filter. If omitted, the embedding worker default applies (currently `["CLAUSE", "BODY"]`).

### Step: indexing

Writes chunks + embeddings + metadata to Elasticsearch. Final step.

**Config (required when enabled):**

```json
{
  "step_id": "indexing",
  "enabled": true,
  "step_config": {
    "index_name": "contracts-v1",
    "metadata_fields": [
      { "source": "title", "es_field": "doc_title", "es_type": "text" },
      { "source": "dossier_name", "es_field": "dossier", "es_type": "keyword" },
      { "source": "create_date", "es_field": "created_at", "es_type": "date" },
      { "source": "file_size", "es_field": "size_bytes", "es_type": "integer" }
    ],
    "include_field_extraction": true,
    "field_extraction_fields": ["contract_type", "effective_date"],
    "breadcrumb_separator": " > ",
    "chunk_types": ["CLAUSE", "BODY"]
  }
}
```

**Config properties:**

| Property | Type | Required | Description |
|----------|------|----------|-------------|
| `index_name` | string | Yes | ES index name. Must match `^[a-z0-9][a-z0-9_-]*$`. |
| `metadata_fields` | array | Yes | Maps `document_metadata` columns to ES fields. |
| `include_field_extraction` | boolean | Yes | Whether to include LLM-extracted fields. |
| `field_extraction_fields` | array | If `include_field_extraction` is true | Which extracted field names to include. |
| `breadcrumb_separator` | string | Yes | Separator for hierarchy breadcrumbs. Default: `" > "`. |
| `chunk_types` | array | No | Which chunk types to index. |

**Valid `source` values for `metadata_fields`:** `title`, `dossier_name`, `dossier_reference`, `create_date`, `modify_date`, `filename`, `extension`, `file_size`, `tray_name`, `container_id`.

**Valid `es_type` values:** `keyword`, `text`, `date`, `integer`, `float`, `boolean`.

### Chunk Types

The steps `embedding`, `anonymisation`, and `indexing` support a `chunk_types` filter. Valid values:

```
HEADER, TABLE_OF_CONTENT, HEADING, FOOTER, CLAUSE, BODY, PREAMBLE,
DEFINITIONS, SIGNATURE, SCHEDULE, BOILERPLATE
```

Default (when not specified): `["CLAUSE", "BODY"]`

Match `chunk_types` across steps -- if embedding filters to `["CLAUSE", "BODY"]`, indexing should use the same to avoid indexing chunks without embeddings.

---

## 6. SQL WHERE Clause Guide

### Syntax

You write only the condition. The system wraps it:

```sql
SELECT dm.row_key FROM document_metadata dm WHERE (<your clause>)
```

### Available Columns

#### document_metadata (dm) -- base table

| Column | Type | Description |
|--------|------|-------------|
| `row_key` | nvarchar(100) | Primary key, unique document ID |
| `partition_key` | nvarchar(100) | Partition key from source system |
| `content_id` | nvarchar(200) | Content identifier in source DMS |
| `doc_version` | nvarchar(50) | Document version string |
| `title` | nvarchar(500) | Document title |
| `blob_name` | nvarchar(500) | Azure blob storage name |
| `filename` | nvarchar(500) | Original filename |
| `extension` | nvarchar(50) | File extension (e.g., `.pdf`, `.docx`) |
| `file_size` | bigint | File size in bytes |
| `full_path` | nvarchar(1000) | Full path in source system |
| `dossier_id` | nvarchar(200) | Dossier/case identifier |
| `dossier_name` | nvarchar(500) | Dossier/case name |
| `dossier_reference` | nvarchar(200) | Dossier reference number |
| `tray_id` | nvarchar(200) | Tray identifier |
| `tray_name` | nvarchar(500) | Tray name |
| `tray_number` | nvarchar(100) | Tray number |
| `container_id` | nvarchar(200) | Container identifier |
| `create_date` | datetimeoffset | Document creation date |
| `modify_date` | datetimeoffset | Document last modified date |
| `doc_base_key` | nvarchar (computed) | Base key without version suffix |
| `doc_version_num` | int (computed) | Numeric version from row_key |

#### document_system_state (sys)

| Column | Type | Description |
|--------|------|-------------|
| `index_status` | nvarchar(50) | `pending`, `indexed`, `excluded`, `error` |
| `first_seen_at` | datetimeoffset | When document was first seen |
| `last_synced_at` | datetimeoffset | Last sync timestamp |

#### extraction_outputs (eo)

| Column | Type | Description |
|--------|------|-------------|
| `extracted_text` | nvarchar(max) | Full text. **FULLTEXT INDEXED** -- use `CONTAINS()` or `FREETEXT()` |
| `content_length` | int | Character count |
| `extractor_version` | nvarchar(100) | Extraction tool version |
| `extraction_meta` | nvarchar(max) | Metadata as JSON |
| `completed_at` | datetimeoffset | When extraction completed |

#### field_extraction_outputs (feo)

| Column | Type | Description |
|--------|------|-------------|
| `model` | nvarchar(200) | LLM model used |
| `fields` | nvarchar(max) | Extracted fields as JSON |
| `stopped` | bit | 1 if stopped by a stop condition |
| `stop_field` | nvarchar(200) | Field that triggered stop |
| `stop_value` | nvarchar(500) | Value that triggered stop |
| `input_chars` | int | Input characters sent to LLM |
| `prompt_tokens` | int | LLM prompt tokens |
| `completion_tokens` | int | LLM completion tokens |
| `completed_at` | datetimeoffset | When completed |

#### chunking_runs (cr)

| Column | Type | Description |
|--------|------|-------------|
| `chunk_count` | int | Number of chunks produced |
| `chunking_mode` | nvarchar(50) | `'fixed'` or `'llm'` |
| `template` | nvarchar(max) | Chunking template as JSON |
| `completed_at` | datetimeoffset | When completed |

#### embedding_runs (er)

| Column | Type | Description |
|--------|------|-------------|
| `model` | nvarchar(200) | Embedding model (e.g., `voyage-3-large`) |
| `dims` | int | Vector dimensionality |
| `embed_chunk_types` | nvarchar(max) | Chunk types embedded (JSON array) |
| `total_chunks` | int | Total chunks in document |
| `embedded_chunks` | int | Chunks that received embeddings |
| `completed_at` | datetimeoffset | When completed |

#### anonymisation_runs (ar)

| Column | Type | Description |
|--------|------|-------------|
| `total_entities_anonymised` | int | Total entities anonymised |
| `regex_entities_removed` | int | Entities removed via regex |
| `llm_entities_extracted` | int | Entities extracted via LLM |
| `processed_chunk_count` | int | Chunks processed |
| `total_chunk_count` | int | Total chunks |
| `total_prompt_tokens` | int | LLM prompt tokens |
| `total_completion_tokens` | int | LLM completion tokens |
| `model` | nvarchar(200) | LLM model used |
| `completed_at` | datetimeoffset | When completed |

#### indexing_outputs (io)

| Column | Type | Description |
|--------|------|-------------|
| `index_name` | nvarchar(200) | Target ES index |
| `documents_indexed` | int | ES documents indexed |
| `errors` | int | Indexing errors |
| `total_chunks` | int | Total chunks processed |
| `documents_built` | int | ES documents built |
| `completed_at` | datetimeoffset | When completed |

### Ambiguous Column Names

These columns exist on multiple tables. You **must** use the table alias prefix:

| Column | Present On | Example Usage |
|--------|-----------|---------------|
| `row_key` | All tables | Never needed in WHERE clauses |
| `completed_at` | eo, feo, cr, er, ar, io | `eo.completed_at > '2026-01-01'` |
| `model` | feo, er, ar | `feo.model = 'gpt-4o'` |
| `total_chunks` | er, io | `er.total_chunks > 100` |

Unambiguous columns (e.g., `extension`, `index_status`, `chunk_count`) can be used without a prefix.

### Operators and Functions

All standard T-SQL comparison and logical operators:

- `=`, `!=`, `<>`, `<`, `>`, `<=`, `>=`
- `AND`, `OR`, `NOT`
- `LIKE '%pattern%'`, `IN ('a', 'b')`, `BETWEEN x AND y`
- `IS NULL`, `IS NOT NULL`
- `CAST(...)`, `CONVERT(...)`, `LEN(...)`, `LEFT(...)`, `RIGHT(...)`, `SUBSTRING(...)`
- `DATEPART(...)`, `DATEDIFF(...)`, `DATEADD(...)`, `LOWER(...)`, `UPPER(...)`

### Full-Text Search

The column `eo.extracted_text` has a full-text index. Use `CONTAINS()` or `FREETEXT()`:

| Pattern | Example |
|---------|---------|
| Single keyword | `CONTAINS(eo.extracted_text, 'contract')` |
| AND keywords | `CONTAINS(eo.extracted_text, 'contract AND termination')` |
| OR keywords | `CONTAINS(eo.extracted_text, 'contract OR agreement')` |
| Proximity | `CONTAINS(eo.extracted_text, 'NEAR((contract, termination), 5)')` |
| Prefix match | `CONTAINS(eo.extracted_text, '"arbeid*"')` |
| Natural language | `FREETEXT(eo.extracted_text, 'employment termination notice period')` |

### Forbidden Patterns

These are blocked in all WHERE clauses and explore queries:

| Pattern | Error |
|---------|-------|
| `;` | Semicolons are not allowed |
| `INSERT`, `UPDATE`, `DELETE`, `MERGE`, `TRUNCATE` | DML statements are not allowed |
| `CREATE`, `ALTER`, `DROP` | DDL statements are not allowed |
| `EXEC`, `EXECUTE` | EXEC/EXECUTE is not allowed |
| `xp_*`, `sp_*` | System procedure calls are not allowed |
| `GRANT`, `REVOKE`, `DENY` | Permission statements are not allowed |
| `SHUTDOWN`, `KILL`, `RECONFIGURE` | Server commands are not allowed |
| `OPENROWSET`, `OPENDATASOURCE`, `OPENQUERY` | External data access is not allowed |
| `BULK INSERT` | BULK INSERT is not allowed |
| `WAITFOR` | WAITFOR is not allowed |
| `INTO` | INTO is not allowed |
| `--`, `/*` | SQL comments are not allowed |

### WHERE Clause Examples

```sql
-- Match by extension
extension = '.pdf'

-- Multiple extensions
extension IN ('.pdf', '.docx', '.xlsx')

-- Pattern match on dossier name (case-insensitive)
dossier_name LIKE '%contract%'

-- Date range
create_date >= '2025-01-01' AND create_date < '2026-01-01'

-- Combined conditions
extension = '.pdf' AND dossier_name LIKE '%contract%' AND file_size > 1024

-- Exclude certain dossiers
extension = '.pdf' AND dossier_id NOT IN ('archive-001', 'archive-002')

-- NULL handling
extension = '.pdf' AND tray_name IS NOT NULL

-- By container
container_id = 'container-abc-123'

-- Large files not yet indexed
file_size > 1000000 AND sys.index_status = 'pending'

-- Documents with extracted text containing a keyword
extension = '.docx' AND CONTAINS(eo.extracted_text, 'huurovereenkomst')

-- Stopped field extractions
feo.stopped = 1

-- Documents with many chunks
cr.chunk_count > 50

-- Heavily anonymised documents
ar.total_entities_anonymised > 100

-- Extracted after a specific date
eo.completed_at > '2026-01-01'

-- Only latest document versions (computed column)
doc_version_num = (
  SELECT MAX(dm2.doc_version_num)
  FROM document_metadata dm2
  WHERE dm2.doc_base_key = dm.doc_base_key
)
```

### Tips

1. **Always test with preview first.** `POST /api/rules/preview` catches SQL errors without side effects.
2. **String values use single quotes.** T-SQL: `'value'`.
3. **`extension` includes the dot.** Values: `'.pdf'`, `'.docx'`.
4. **`LIKE` is case-insensitive** in the default collation.
5. **Subqueries are allowed** as long as they don't use forbidden patterns.

---

## 7. Syncing Rules to the Pipeline

### Sync All Rules

```
POST /api/rules/sync
```

No request body. Evaluates all active rules against all documents.

**Response:**
```json
{
  "new_queued": 150,
  "already_done": 3200,
  "cancelled": 12
}
```

- `new_queued`: New document-step pairs created and enqueued.
- `already_done`: Document-step pairs already completed (skipped).
- `cancelled`: Pending pairs removed because no active rule targets them.

### Preview Sync (Dry Run)

```
POST /api/rules/preview
Content-Type: application/json
```

```json
{
  "where_sql": "extension = '.pdf'",
  "steps": [
    { "step_id": "extraction", "enabled": true },
    { "step_id": "chunking", "enabled": true }
  ]
}
```

**Response:**
```json
{
  "new_queued": 150,
  "already_done": 30,
  "would_cancel": 5
}
```

Does NOT modify any data.

### When to Sync

**Must sync after:**
- Creating a new rule.
- Updating `where_sql`, `steps`, or `active`.
- Rolling back a rule version.

**No sync needed after:**
- Updating only `name` or `description`.
- Re-running steps (re-run handles state directly).
- Deleting a rule (auto-syncs).

### Sync is Idempotent

Calling sync multiple times is safe. Already-processed documents are counted as `already_done`. Avoid tight loops since it evaluates all rules against all documents.

### Batch Changes

```
# Good: batch changes, sync once
POST /api/rules         (create rule A)
PUT  /api/rules/{id}    (update rule B)
POST /api/rules/sync    (one sync covers everything)
```

---

## 8. Monitoring and Validation

### 8.1 Validate Rule Pipeline (Per-Step Progress)

```
POST /api/rules/validate
Content-Type: application/json
```

```json
{ "ruleId": "a1b2c3d4-..." }
```

**Response:**
```json
{
  "ruleId": "a1b2c3d4-...",
  "ruleName": "Contract PDFs",
  "totalMatched": 150,
  "steps": [
    {
      "step_id": "extraction",
      "step_display_name": "Extraction",
      "enabled": true,
      "shouldRunCount": 150,
      "doneCount": 148,
      "errorCount": 2,
      "stoppedCount": 0
    },
    {
      "step_id": "chunking",
      "step_display_name": "Chunking",
      "enabled": true,
      "shouldRunCount": 148,
      "doneCount": 140,
      "errorCount": 0,
      "stoppedCount": 0
    }
  ],
  "validatedAt": "2026-02-24T12:00:00.000Z"
}
```

### 8.2 Rule Counts (Quick Overview)

```
GET /api/rules/counts
```

Returns a map of rule ID to matched document count.

### 8.3 Rule Documents (Browse Individual States)

```
GET /api/rules/{ruleId}/documents?page=1&pageSize=25&sortField=filename&sortDirection=asc&search=invoice
```

**Query parameters:**

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `page` | int | `1` | Page number (1-based) |
| `pageSize` | int | `25` | Items per page |
| `sortField` | string | `row_key` | Column to sort by |
| `sortDirection` | `asc`/`desc` | `asc` | Sort direction |
| `search` | string | (none) | Free-text search across filename, title, blob_name, dossier_name |

**Allowed sort columns:** `row_key`, `filename`, `extension`, `dossier_id`, `create_date`, `modify_date`, `file_size`, `title`.

Each document includes per-step state flags: `*_should`, `*_done`, `*_error`, `*_stopped` for every pipeline step.

---

## 9. Re-running Steps

```
POST /api/rules/rerun
Content-Type: application/json
```

```json
{
  "rule_id": "a1b2c3d4-...",
  "step_ids": ["extraction", "chunking"]
}
```

**Response:**
```json
{ "reset_count": 150 }
```

**What happens:**
1. For all documents matched by the rule, the specified steps' `document_step_state` rows are reset (`is_done = 0`, `error = NULL`).
2. The database trigger detects the change and enqueues the reset steps.
3. Downstream steps are re-evaluated when their dependencies complete.

**Common reasons to re-run:**
- Extraction model or Tika version was upgraded.
- Chunking algorithm was improved.
- Field extraction prompt was changed.
- Embedding model was updated.

Re-running only a downstream step (e.g., `embedding`) without its dependencies works fine -- it reprocesses using existing upstream output.

---

## 10. Version History and Rollback

### List Versions

```
GET /api/rules/{ruleId}/versions
```

Returns all version snapshots in descending order (newest first).

```json
[
  {
    "version_id": 42,
    "rule_id": "a1b2c3d4-...",
    "version_num": 3,
    "name": "Contract PDFs",
    "description": "Updated with new fields",
    "where_sql": "dossier_name LIKE '%contract%'",
    "priority": 10,
    "is_active": true,
    "steps": [...],
    "created_at": "2026-02-21T14:30:00.000Z"
  }
]
```

### Rollback to a Version

```
POST /api/rules/{ruleId}/versions
Content-Type: application/json
```

```json
{ "version_num": 2 }
```

**Response:** The updated `Rule` object reflecting the rolled-back state.

Rolling back creates a **new** version (the rollback itself is versioned). It does NOT auto-sync -- call sync separately to apply the change.

### What Gets Versioned

A new version is created on substantive changes:
- `name`
- `description`
- `where_sql`
- `priority`
- `steps` (any change to step IDs, configs, or enabled flags)

Toggling `active` does NOT create a version.

---

## 11. Document Inspection

These endpoints let agents inspect the output of each pipeline step for individual documents.

### 11.1 List Documents

```
GET /api/documents?page=1&pageSize=25&sortField=filename&sortDirection=asc&search=contract&index_status=pending&extension=.pdf
```

Returns paginated document list with metadata and `index_status`.

### 11.2 View Extracted Text

```
GET /api/documents/{rowKey}/extraction
```

Returns the raw extracted text, content length, extractor version, and metadata.

```json
{
  "extracted_text": "Full text content...",
  "content_length": 45230,
  "extractor_version": "tika-0.3.6",
  "extraction_meta": { ... },
  "completed_at": "2026-02-20T10:00:00.000Z"
}
```

### 11.3 View Field Extraction Results

```
GET /api/documents/{rowKey}/field-extraction
```

Returns the LLM-extracted structured fields, stop status, and token usage.

```json
{
  "model": "gpt-4o",
  "fields": { "contract_type": "lease", "effective_date": "2025-06-01" },
  "stopped": false,
  "stop_field": null,
  "stop_value": null,
  "input_chars": 8000,
  "prompt_tokens": 2100,
  "completion_tokens": 150,
  "completed_at": "2026-02-20T11:00:00.000Z"
}
```

### 11.4 View Chunks

```
GET /api/documents/{rowKey}/chunks
```

Returns the full chunk tree with content, hierarchy paths, and chunk types.

```json
{
  "chunks": [
    {
      "content": "Article 1. Definitions...",
      "start_line": 1,
      "end_line": 15,
      "depth": 0,
      "hierarchy_path": "Article 1",
      "rule_type": "heading",
      "pattern_used": "article_heading",
      "chunk_type": "DEFINITIONS",
      "chunk_index": 0
    }
  ],
  "chunk_count": 42,
  "chunking_mode": "llm",
  "completed_at": "2026-02-20T12:00:00.000Z"
}
```

### 11.5 View Anonymisation Results

```
GET /api/documents/{rowKey}/anonymisation
```

Returns anonymised chunks, cipher map, entity summary, and processing stats.

```json
{
  "anonymised_chunks": [
    { "content": "Article 1. [PERSON_1] agrees to...", "chunk_type": "CLAUSE", "chunk_index": 0 }
  ],
  "cipher_map": { "PERSON_1": ["Jan de Vries"] },
  "entity_summary": { "PERSON": 5, "ORGANIZATION": 2, "PHONE": 1 },
  "total_entities_anonymised": 8,
  "regex_entities_removed": 2,
  "llm_entities_extracted": 6,
  "model": "gpt-4o-mini",
  "total_prompt_tokens": 15000,
  "total_completion_tokens": 3000,
  "total_chunk_count": 42,
  "processed_chunk_count": 35,
  "completed_at": "2026-02-20T13:00:00.000Z"
}
```

### 11.6 Bulk Update Index Status

```
POST /api/documents/bulk-update
Content-Type: application/json
```

```json
{
  "row_keys": ["doc-001", "doc-002"],
  "target_status": "excluded"
}
```

Valid statuses: `pending`, `excluded`, `indexed`, `error`.

---

## 12. Error Handling

### Error Response Format

```json
{ "error": "Human-readable error message" }
```

### Status Codes

| Status | Meaning | Common Causes |
|--------|---------|---------------|
| `400` | Bad Request | Missing fields, invalid SQL, invalid config, invalid chunk types |
| `404` | Not Found | Rule ID or version number does not exist |
| `500` | Internal Server Error | Database failure, stored procedure error |

### SQL Validation Errors

- **Client-side** (forbidden patterns): e.g., `"Semicolons are not allowed"`.
- **Server-side** (syntax/column errors): e.g., `"Invalid column name 'nonexistent_column'"`.

### Agent Error Handling Strategy

1. **Always preview first.** `POST /api/rules/preview` catches SQL errors without side effects.
2. **Check status codes.** Non-2xx = failed.
3. **Retry on 500** with exponential backoff (may be transient).
4. **Do not retry on 400.** Fix the request.
5. **Do not retry on 404.** Verify the resource exists.

---

## 13. Best Practices

### Priority Strategy

- Priority 0: Most specific, critical rules.
- Priority 50-100: Broad fallback rules.
- Leave gaps (0, 10, 20, ...) for future insertions.

### Incremental Workflow

1. Start with a narrow WHERE clause on a small document set.
2. Validate with `POST /api/rules/validate` after sync + processing.
3. Broaden the WHERE clause once satisfied.
4. Sync again.

### Step Configuration

- **Always include `extraction`** as the first step.
- **Include `chunking`** if you need embedding or indexing.
- **`field_extraction` is optional** -- only when you need structured LLM-extracted metadata.
- **Match `chunk_types` across steps** (embedding and indexing should use the same filter).
- **Use `stop_values`** to automatically halt processing for unwanted documents.

### Rule Naming

Use descriptive names:
- "Contract PDFs - full pipeline"
- "Archive documents - extraction only"
- "Large files > 10MB - with anonymisation"

---

## 14. Complete API Reference Table

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/api/rules/schema` | Schema documentation (start here) |
| `POST` | `/api/rules/explore` | Run exploratory SQL queries |
| `POST` | `/api/rules/preview` | Dry-run preview of a WHERE clause |
| `GET` | `/api/rules` | List all rules |
| `POST` | `/api/rules` | Create a rule |
| `GET` | `/api/rules/{ruleId}` | Get a single rule |
| `PUT` | `/api/rules/{ruleId}` | Update a rule (partial) |
| `DELETE` | `/api/rules/{ruleId}` | Delete a rule (+ auto-sync) |
| `GET` | `/api/rules/counts` | Match counts for all rules |
| `POST` | `/api/rules/sync` | Sync all active rules to pipeline |
| `POST` | `/api/rules/validate` | Per-step progress for a rule |
| `POST` | `/api/rules/rerun` | Re-run steps for a rule |
| `GET` | `/api/rules/{ruleId}/documents` | Documents matched by a rule |
| `GET` | `/api/rules/{ruleId}/versions` | Version history |
| `POST` | `/api/rules/{ruleId}/versions` | Rollback to a version |
| `GET` | `/api/pipeline-steps` | List registered pipeline steps |
| `GET` | `/api/documents` | List documents (paginated) |
| `GET` | `/api/documents/{rowKey}/extraction` | View extracted text |
| `GET` | `/api/documents/{rowKey}/field-extraction` | View LLM-extracted fields |
| `GET` | `/api/documents/{rowKey}/chunks` | View chunks |
| `GET` | `/api/documents/{rowKey}/anonymisation` | View anonymisation results |
| `POST` | `/api/documents/bulk-update` | Bulk update index status |

---

## 15. Type Definitions

```typescript
// -- Core Types --

interface Rule {
  id: string;                                    // UUID
  name: string;
  description: string;
  where_sql: string;
  priority: number;                              // lower = higher priority
  steps: RuleStep[];
  active: boolean;
  version_num: number;
  created_at: string;                            // ISO 8601
  updated_at: string;                            // ISO 8601
}

interface RuleStep {
  step_id: string;
  step_config: Record<string, unknown> | null;
  enabled: boolean;
}

type PipelineStepId =
  | "extraction"
  | "field_extraction"
  | "chunking"
  | "anonymisation"
  | "embedding"
  | "indexing";

// -- Sync & Preview --

interface SyncResult {
  new_queued: number;
  already_done: number;
  cancelled: number;
}

interface SyncPreviewResult {
  new_queued: number;
  already_done: number;
  would_cancel: number;
}

// -- Re-run --

interface RerunRequest {
  rule_id: string;
  step_ids: string[];
}

interface RerunResult {
  reset_count: number;
}

// -- Versions --

interface RuleVersion {
  version_id: number;
  rule_id: string;
  version_num: number;
  name: string;
  description: string;
  where_sql: string;
  priority: number;
  is_active: boolean;
  steps: RuleStep[];
  created_at: string;                            // ISO 8601
}

// -- Validation --

interface PipelineValidationResult {
  ruleId: string;
  ruleName: string;
  totalMatched: number;
  steps: PipelineStepValidation[];
  validatedAt: string;                           // ISO 8601
}

interface PipelineStepValidation {
  step_id: string;
  step_display_name: string;
  enabled: boolean;
  shouldRunCount: number;
  doneCount: number;
  errorCount: number;
  stoppedCount: number;
}

// -- Field Extraction Config --

interface FieldExtractionConfig {
  fields: ExtractionFieldDef[];
  max_input_chars: number;
  fixed_metadata?: Record<string, string>;
}

interface ExtractionFieldDef {
  name: string;
  data_type: "string" | "number" | "boolean" | "date" | "enum";
  description: string;
  enum_options?: EnumOption[];                   // required if data_type is "enum"
  stop_values?: string[];
}

interface EnumOption {
  value: string;
  description: string;
}

// -- Indexing Config --

interface IndexingConfig {
  index_name: string;
  metadata_fields: IndexingMetadataField[];
  include_field_extraction: boolean;
  field_extraction_fields: string[];
  breadcrumb_separator: string;
  chunk_types: ChunkType[];
}

interface IndexingMetadataField {
  source: string;
  es_field: string;
  es_type: "keyword" | "text" | "date" | "integer" | "float" | "boolean";
}

// -- Chunk Types --

type ChunkType =
  | "HEADER"
  | "TABLE_OF_CONTENT"
  | "HEADING"
  | "FOOTER"
  | "CLAUSE"
  | "BODY"
  | "PREAMBLE"
  | "DEFINITIONS"
  | "SIGNATURE"
  | "SCHEDULE"
  | "BOILERPLATE";

// -- Pipeline Steps --

interface PipelineStep {
  step_id: string;
  queue_name: string;
  display_name: string;
  display_order: number;
  is_active: boolean;
}
```
