# Index Manager

A Next.js web application and API server for managing the Open Legal RAG document processing pipeline. It provides a browser-based UI for inspecting documents, monitoring pipeline progress, and viewing rules, alongside a comprehensive REST API consumed by both the UI and a companion MCP server that exposes the same capabilities to AI agents.

## What It Does

Index Manager is the control plane for the Open Legal RAG pipeline. It connects to the central MSSQL database and provides:

- **Dashboard** -- aggregate pipeline statistics (total documents, unmatched, processing, complete, error, stopped).
- **Document explorer** -- paginated, sortable, filterable view of all active documents with per-step pipeline state (extraction, field extraction, chunking, anonymisation, embedding, indexing).
- **Rule management** -- CRUD for pipeline rules (SQL-first `match_sql` queries that select documents for processing), with version history, rollback, validation, and dry-run preview.
- **Rule explorer** -- three-panel UI: rule list, matched documents, and per-document chunk viewer with hierarchy visualization.
- **Pipeline operations** -- sync (evaluate all active rules and enqueue work), rerun (reset and re-queue steps), rerun errored documents, and wake the pipeline bridge.
- **Data exploration API** -- read-only SQL query execution against the pipeline database, used by the MCP server for agent-driven analysis.
- **Search exclusions** -- mark documents or individual chunks for removal from the Elasticsearch search index.
- **Search system reviews** -- structured feedback entries about search quality, linked to indexes and categories.
- **Agent knowledge store** -- persistent memories and optimization suggestions for AI agents, with full-text search.
- **Schema introspection** -- token-efficient database schema discovery for agents (tables, columns, types, foreign keys).

## Architecture

```
+------------------+        +------------------+        +-------------------+
|   Browser UI     | -----> |   Next.js App    | -----> |   MSSQL Database  |
|  (React client)  |  HTTP  |  (API routes +   |  mssql |  (datamanager)    |
+------------------+        |   SSR pages)     |        +-------------------+
                            +------------------+
                                    ^
+------------------+                |
|   MCP Server     | ---- HTTP ---->+-----------> Elasticsearch
|  (stdio / HTTP)  |                              (search exclusion deletes)
+------------------+
```

The application is a single Next.js 16 app using the App Router. The frontend is a client-rendered SPA with server-side layout. API routes under `src/app/api/` handle all data operations via the `mssql` driver connecting to an Azure SQL Database. The MCP server is a separate Node.js process that calls the Next.js API routes over HTTP.

### Database

All state lives in the shared `datamanager` MSSQL database. Key tables include:

- `document_metadata` -- a view on `document_metadata_all` filtered to `is_active = 1`, providing source document metadata.
- `document_step_state` -- per-document, per-step pipeline state (should_run, is_done, error, stopped, config).
- `pipeline_rules` / `pipeline_rule_steps` / `pipeline_rule_versions` -- rule definitions, step configurations, and version history.
- `pipeline_steps` / `pipeline_step_dependencies` -- step registry and DAG dependency graph.
- `extraction_outputs`, `field_extraction_outputs`, `chunking_runs`, `chunking_outputs`, `embedding_runs`, `anonymisation_runs`, `anonymisation_outputs`, `indexing_outputs` -- pipeline step output tables.
- `document_system_state` -- system-level state including index status and problem document tracking.
- `document_search_exclusions` -- exclusion records for removing content from search indexes.
- `agent_system_memories` / `agent_optimization_suggestions` -- agent knowledge tables.

Explore queries run under the `rule_validator` SQL user (SELECT-only) via `EXECUTE AS USER` for safety.

## Directory Structure

```
index_manager/
  src/
    app/
      page.tsx                          Dashboard (stats cards)
      documents/page.tsx                Document explorer
      rules/
        page.tsx                        Rule list (read-only view)
        explore/page.tsx                Three-panel rule explorer
      api/
        health/route.ts                 GET /api/health
        stats/route.ts                  GET /api/stats
        filters/route.ts               GET /api/filters
        documents/route.ts             GET /api/documents
        documents/[rowKey]/
          chunks/route.ts              GET  document chunks
          extraction/route.ts          GET  extracted text
          field-extraction/route.ts    GET  LLM-extracted fields
          anonymisation/route.ts       GET  anonymised chunks
        rules/
          route.ts                     GET/POST rules
          [ruleId]/route.ts            GET/PUT/DELETE single rule
          [ruleId]/documents/route.ts  GET  documents matched by rule
          [ruleId]/versions/route.ts   GET/POST  version history, rollback
          sync/route.ts                POST sync all rules
          rerun/route.ts               POST rerun steps for a rule
          rerun-errors/route.ts        POST retry errored documents
          preview/route.ts             POST dry-run match_sql
          validate/route.ts            POST validate rule pipeline state
          explore/route.ts             POST read-only SQL execution
          counts/route.ts              GET  per-rule match counts
          schema/route.ts              GET  metadata column schema
          step-schemas/route.ts        GET  step config schemas
        pipeline-steps/route.ts        GET  registered pipeline steps
        pipeline/wake/route.ts         POST wake the pipeline bridge
        column-update/route.ts         POST update a cell value
        schema/describe/route.ts       GET  database schema introspection
        agent-knowledge/route.ts       GET/POST agent knowledge entries
        agent-knowledge/[kind]/[id]/   GET/PUT/DELETE single entry
        search-indices/[indexName]/    DELETE Elasticsearch index only
        search-exclusions/route.ts     GET/POST search exclusions
        search-reviews/route.ts        GET/POST search system reviews
      global-error.tsx                 Sentry error boundary
      layout.tsx                       Root layout with sidebar
    lib/
      db.ts                            MSSQL connection pool (mssql driver)
      queries.ts                       Document, stats, chunk, extraction queries
      rule-queries.ts                  Rule CRUD, sync, rerun, version management
      rule-match-sql.ts                Match SQL normalization for execution
      rule-sql-normalization.ts        SQL formatting and normalization
      rule-validation.ts               Step config validation (field extraction, indexing, etc.)
      rule-step-input.ts               Input normalization for rule steps
      sql-validation.ts                Client-side SQL safety checks
      sql-timeouts.ts                  SQL timeout constants and error formatting
      types.ts                         Shared TypeScript types and constants
      blob-storage.ts                  Azure Blob/File Share storage client
      search-index-client.ts           Elasticsearch client for search deletions and index deletes
      search-exclusion-queries.ts      Search exclusion CRUD
      search-review-queries.ts         Search system review CRUD
      agent-knowledge-queries.ts       Agent knowledge CRUD
      schema-describe.ts               Database schema introspection
      pipeline-step-schemas.ts         Machine-readable step config schemas
      chunk-hierarchy.ts               Build chunk tree from flat list
      chunk-annotation.ts              Chunk annotation utilities
      utils.ts                         Tailwind CSS utility (cn)
    components/
      layout/app-sidebar.tsx           Navigation sidebar (Dashboard, Documents, Rules)
      dashboard/stats-cards.tsx         Pipeline status cards
      documents/
        data-table.tsx                 Paginated document table
        columns.tsx                    Table column definitions
        toolbar.tsx                    Search and filter toolbar
      rules/
        rule-list.tsx                  Rule listing with sync/rerun controls
        rule-validation.tsx            Rule pipeline validation display
        rule-progress.tsx              Per-step progress bars
        rule-history.tsx               Version history panel
        rule-sql-viewer.tsx            SQL syntax display
        rerun-dialog.tsx               Rerun confirmation dialog
        explore-rule-list.tsx          Left panel: rule picker
        explore-document-table.tsx     Center panel: matched documents
        explore-chunk-viewer.tsx       Right panel: chunk hierarchy viewer
        explore-filter-chips.tsx       Filter chip bar for explore
        chunk-visualization.tsx        Chunk content renderer
      ui/                             shadcn/ui component library
    hooks/
      use-mobile.ts                   Responsive breakpoint hook
  mcp-server/                         MCP server (separate package)
  Dockerfile                          Multi-stage Docker build
  docker-compose.yml                  Local development compose
  next.config.ts                      Next.js config (standalone output + Sentry)
  instrumentation.ts                  Sentry server-side init
  instrumentation-client.ts           Sentry client-side init
  package.json                        Dependencies and scripts
  .env.example                        Environment variable template
```

## Environment Variables

### Required

| Variable | Description |
|----------|-------------|
| `SQL_CONNECTION_STRING` | ADO.NET-style connection string for MSSQL. Mutually exclusive with the individual `MSSQL_*` variables below. Used in production (Azure Container App). |

### Individual MSSQL variables (alternative to connection string)

| Variable | Default | Description |
|----------|---------|-------------|
| `MSSQL_HOST` | `localhost` | SQL Server hostname |
| `MSSQL_PORT` | `1433` | SQL Server port |
| `MSSQL_DATABASE` | `datamanager` | Database name |
| `MSSQL_USER` | `sa` | SQL username |
| `MSSQL_PASSWORD` | (empty) | SQL password |
| `MSSQL_ENCRYPT` | `true` | Enable TLS encryption |
| `MSSQL_TRUST_SERVER_CERTIFICATE` | `false` | Trust self-signed certificates |

### Optional

| Variable | Default | Description |
|----------|---------|-------------|
| `PORT` | `3000` | HTTP listen port |
| `BRIDGE_FUNCTION_URL` | (none) | URL of the pipeline bridge function for HTTP wake fallback |
| `BRIDGE_WAKE_TIMEOUT_SECONDS` | `15` | Timeout for bridge wake calls (min 2) |
| `MSSQL_REQUEST_TIMEOUT_MS` | `15000` | SQL query timeout in milliseconds |
| `MSSQL_CONNECTION_TIMEOUT_MS` | `15000` | SQL connection timeout in milliseconds |
| `AZURE_STORAGE_CONNECTION_STRING` | (none) | Azure Storage for file share access |
| `AZURE_STORAGE_SHARE_NAME` | `index-manager-data` | Azure File Share name |
| `ELASTICSEARCH_URL` | (none) | Elasticsearch base URL for search exclusion deletes |
| `ELASTICSEARCH_USERNAME` | (none) | Elasticsearch basic auth username |
| `ELASTICSEARCH_PASSWORD` | (none) | Elasticsearch basic auth password |
| `NEXT_PUBLIC_SENTRY_DSN` | (none) | Sentry DSN for error tracking |
| `SENTRY_ENVIRONMENT` | `dev` | Sentry environment tag |

## Deployment

The application is deployed as a Docker container on Azure Container Apps.

### Docker Build

The Dockerfile uses a multi-stage build:

1. **deps** -- `node:22-alpine`, installs dependencies with `npm ci`.
2. **builder** -- copies source and runs `npm run build` (Next.js standalone output).
3. **runner** -- copies the standalone build output, runs as non-root `nextjs` user on port 3000.

The standalone output mode (`output: "standalone"` in `next.config.ts`) produces a self-contained `server.js` that does not require `node_modules` at runtime.

### CI/CD

Deployment is triggered manually via `workflow_dispatch` in `.github/workflows/deploy-index-manager.yml`, which calls the reusable `build-deploy-app.yml` workflow. This builds the Docker image on the GitHub Actions runner, pushes to Azure Container Registry (`REDACTED`), and updates the Container App revision.

### Health Check

`GET /api/health` -- returns `{"status": "healthy"}` (200) or `{"status": "unhealthy"}` (503) based on database connectivity.

## MCP Server

The `mcp-server/` subdirectory contains a standalone MCP (Model Context Protocol) server that wraps the Index Manager API, exposing pipeline management tools to AI agents. It is a separate npm package (`pipeline-mcp-server`) with its own `package.json` and `tsconfig.json`.

### Transport

The MCP server supports two transports:

- **stdio** (default) -- for use with Claude Desktop, Claude Code, and other MCP clients.
- **HTTP** -- set `MCP_HTTP_PORT` to run as an HTTP server with `StreamableHTTPServerTransport`. Endpoints: `POST /mcp`, `GET /mcp`, `DELETE /mcp`, `GET /health`.

### Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `INDEX_MANAGER_URL` | `http://localhost:3000` | Base URL of the Index Manager API |
| `PIPELINE_ACCESS_LEVEL` | `viewer` | Access control: `viewer`, `operator`, or `admin` |
| `MCP_HTTP_PORT` | (none) | If set, run HTTP transport instead of stdio |

### Access Control

Three levels control which MCP tool actions are available:

- **viewer** -- read-only: explore data, describe schema, list/get rules, fetch guide, inspect step schemas, read-only pipe data.
- **operator** -- also: preview, sync, rerun, rerun_errors, wake.
- **admin** -- full access: create, update, patch, delete, rollback rules; delete Elasticsearch indices; write back data edits; manage knowledge.

### Tools

| Tool | Description |
|------|-------------|
| `explore_data` | Read-only SQL queries against the pipeline database. Supports full SQL or auto-JOIN mode (auto-JOINs `document_metadata` with all pipeline output tables). Also: stats, filters, pipeline_steps. |
| `describe_schema` | Token-efficient database schema discovery. Scope: tables, table, or column. Detail: names, basic, or full. Subset filtering: auto_join, pipeline, or all. |
| `manage_rules` | CRUD for pipeline rules. Actions: list, get, create, update, patch, delete, versions, rollback. Patch action transforms match_sql, description, or step_config via shell commands. |
| `operate_pipeline` | Pipeline state actions. preview: dry-run match_sql. sync: evaluate all active rules. validate: check per-step progress. rerun: reset and re-queue. rerun_errors: retry failed docs. wake: ping bridge. |
| `manage_search_index` | Delete an Elasticsearch index without deleting pipeline rules, SQL outputs, or the rest of the pipeline. |
| `get_guide` | Fetch the agent rule-builder guide (from `documentation/agent-rule-builder-guide.md`). Supports section filtering by number or keyword. |
| `get_step_schemas` | Machine-readable step configuration schemas. Returns required/optional fields, enums, defaults, and examples for each pipeline step. |
| `manage_knowledge` | CRUD for agent knowledge entries (memories and optimization suggestions). Full-text search, optional rule linkage. |
| `pipe_data` | Inspect and fix pipeline output data by piping cell values through bash commands. Supports batch mode (up to 20 row_keys). write_back saves transformed output to allowlisted columns. |

### Command Safety

The `pipe_data` and `manage_rules(patch)` tools execute shell commands with the data value piped to stdin. A blocklist prevents dangerous commands (`rm`, `curl`, `python`, `bash`, `sudo`, etc.), command substitution (`$()`), and output redirection (`>`). Only read-only tools like `head`, `tail`, `grep`, `jq`, `wc`, `sort`, `uniq`, `cut`, `sed` are allowed.

### Running the MCP Server

```bash
cd applications/index_manager/mcp-server
npm install
npm start
```

Or with HTTP transport:

```bash
MCP_HTTP_PORT=8080 npm start
```

## Local Development

### Prerequisites

- Node.js 22+
- Access to the MSSQL database (local or Azure)

### Setup

```bash
cd applications/index_manager
cp .env.example .env
# Edit .env with your database credentials
npm install
npm run dev
```

The development server starts at `http://localhost:3000` with hot reload.

### Scripts

| Script | Description |
|--------|-------------|
| `npm run dev` | Start Next.js dev server with hot reload |
| `npm run build` | Production build (standalone output) |
| `npm start` | Start production server |
| `npm run lint` | Run ESLint |

### Docker (local)

```bash
docker compose up --build
```

## Dependencies

### Runtime

- **next** (16.1.6) -- React framework with App Router and API routes
- **react** / **react-dom** (19.2.3) -- UI library
- **mssql** (12.x) -- Microsoft SQL Server client
- **@azure/storage-blob** / **@azure/storage-file-share** -- Azure Storage SDK
- **@azure/identity** -- Azure credential management
- **@sentry/nextjs** (10.x) -- Error tracking and monitoring
- **@tanstack/react-table** -- Headless table library for document explorer
- **radix-ui** / **shadcn** -- UI component primitives
- **lucide-react** -- Icon library
- **sonner** -- Toast notifications
- **tailwind-merge** / **class-variance-authority** / **clsx** -- CSS utility functions

### MCP Server Runtime

- **@modelcontextprotocol/sdk** (1.12.x) -- MCP protocol implementation
- **zod** (3.x) -- Input validation and schema definition

### Dev

- **typescript** (5.x), **tailwindcss** (4.x), **eslint**, **eslint-config-next**
