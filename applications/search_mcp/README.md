# Search MCP Server

A standalone [Model Context Protocol](https://modelcontextprotocol.io/) (MCP) server that exposes Elasticsearch search, document exploration, quality management, and search review capabilities as MCP tools. It is designed to be consumed by AI assistants (Claude Desktop, Claude Code, or any MCP-compatible client) and provides hybrid keyword/semantic search over chunked document indices.

Part of the [Open Legal RAG](../../README.md) project.

## Architecture

The server has two operating modes controlled by the `MCP_HTTP_PORT` environment variable:

- **stdio mode** (default) -- communicates over stdin/stdout. Used for local development with Claude Desktop or Claude Code.
- **HTTP mode** -- when `MCP_HTTP_PORT` is set, starts an HTTP server using the Streamable HTTP transport with session management. Used for deployment as a Container App.

```
MCP Client (Claude Desktop / Claude Code / custom)
  |
  |  stdio  or  HTTP POST /mcp
  v
+--------------------------------------------------+
|  MCP Server (index.ts)                           |
|                                                  |
|  Tools:                                          |
|    discover_index   -- index & field discovery   |
|    search           -- hybrid keyword/semantic   |
|    explore_chunks   -- document chunk navigation |
|    mark_search_exclusion -- quality exclusions   |
|    save_search_review    -- system-level reviews |
+--------------------------------------------------+
  |                    |                    |
  v                    v                    v
Elasticsearch     Azure OpenAI        Index Manager
(search/read)     (embeddings)        (SQL write-back)
```

### Key design decisions

- **Lazy client initialization**: The Elasticsearch and Azure OpenAI clients are created on first tool call, not at startup. This lets the server start without credentials configured and fail with clear errors only when a tool is actually invoked.
- **Unified query DSL**: A single query string supports keyword search, semantic search, and weighted hybrid combinations. Parsing is handled by `query-parser.ts`, execution by `query-executor.ts`.
- **Language-aware field routing**: Keyword queries are routed to language-specific analyzed fields (`content_en`, `content_de`) when a `document_language` filter is active, falling back to all language fields otherwise.
- **Vector dimension validation**: Before running semantic search, the server checks that the embedding model output dimensions match the index mapping. On mismatch, semantic-only queries fail with a clear error; hybrid queries gracefully fall back to keyword-only.
- **Write operations go through the Index Manager**: Exclusions and reviews are not written to Elasticsearch directly. They are posted to the Index Manager REST API, which handles SQL persistence, document state updates, and Elasticsearch deletions.

## MCP Tools

### `discover_index`

Discover available Elasticsearch indices and their field schemas.

| Parameter | Type | Description |
|-----------|------|-------------|
| `action` | `"list"` or `"describe"` | `list` returns all indices; `describe` returns the field schema for one index |
| `index` | string (optional) | Required when action is `describe` |

**`list`** returns index name, doc count, store size, and health status.

**`describe`** returns filterable fields with their types, recommended filter components (`checkbox-list`, `searchable-list`, `numeric-range`, `date-range`, `boolean-toggle`), facet values for keyword fields (top 50), and min/max bounds for numeric and date fields.

---

### `search`

Search documents using the unified query DSL with optional filters and pagination.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `index` | string | `nda_documents_hq_d1536` | Elasticsearch index to search |
| `query` | string | -- | Query DSL string (see syntax below) |
| `filters` | object (optional) | -- | Field filters (see filter types below) |
| `size` | int 1-100 | 10 | Results per page |
| `search_after` | string (optional) | -- | Base64 pagination cursor from a previous response |

**Query DSL syntax:**

```
plain text                    -- hybrid: keyword + semantic, equal weight
K:(ES query_string syntax)   -- keyword only (supports AND, OR, NOT, "phrases", wildcards)
S:(natural language)          -- semantic only (embedded for kNN vector search)
3*K:(term) S:(concept)       -- weighted hybrid (3:1 keyword to semantic)
```

| Example | Mode | Effect |
|---------|------|--------|
| `confidentiality` | hybrid (1:1) | Keyword + semantic, equal weight |
| `K:(confidentiality AND NOT disclosure)` | keyword only | ES query_string syntax |
| `S:(clause about protecting shared info)` | semantic only | Embedded for kNN |
| `3*K:(termination) S:(end of agreement)` | hybrid (3:1) | Keyword-heavy |

**Filter types:**

| Syntax | Example | ES query |
|--------|---------|----------|
| `{ field: string[] }` | `{ "dossier_name": ["alpha", "beta"] }` | `terms` |
| `{ field: { min, max } }` | `{ "file_size": { "min": 1000 } }` | `range` (gte/lte) |
| `{ field: { from, to } }` | `{ "create_date": { "from": "2024-01-01" } }` | `range` (gte/lte) |
| `{ field: boolean }` | `{ "is_signed": true }` | `term` |

**Returns:** `query_parsed` (keyword/semantic weights), `total_count`, `cursor` (for pagination), and `results[]` with `doc_id`, `content`, `score`, `highlights`, `chunk_type`, `hierarchy_path`, `breadcrumb`, `chunk_index`, `filename`, `dossier_name`, `document_language`.

---

### `explore_chunks`

Navigate a document's chunk hierarchy after finding it via search.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `action` | `"context"`, `"tree"`, `"read"`, or `"breadcrumb"` | -- | Navigation mode |
| `doc_id` | string | -- | `row_key` from search results |
| `chunk_path` | string (optional) | document root | `hierarchy_path` of the target chunk |
| `index` | string (optional) | `nda_documents_hq_d1536` | Elasticsearch index |

- **`context`** -- returns the parent, siblings, and children of the target chunk (previews only).
- **`tree`** -- returns the full document structure as a flat list with path, chunk_type, preview, depth, and children_count.
- **`read`** -- returns the full content of the target chunk plus the previous and next siblings for surrounding context.
- **`breadcrumb`** -- returns the heading trail from document root to the target chunk.

---

### `mark_search_exclusion`

Mark a document or chunk as excluded from search. Requires explicit user direction.

| Parameter | Type | Description |
|-----------|------|-------------|
| `scope` | `"document"` or `"chunk"` | Exclude the whole document or one chunk |
| `doc_id` | string | `row_key` from the search result |
| `reason_kind` | `"low_quality"` or `"irrelevant"` | Classification of the exclusion reason |
| `reason` | string | Short explanation |
| `user_directed` | boolean | Must be `true` |
| `source_index` | string | Elasticsearch index name (required) |
| `chunk_index` | int (optional) | Required when scope is `chunk` |
| `hierarchy_path_snapshot` | string (optional) | Saved for audit/debug |
| `query_text` | string (optional) | The search query that led to the exclusion |
| `metadata` | object (optional) | Structured context (filename, score, etc.) |

Posts to the Index Manager at `POST /api/search-exclusions`. The Index Manager stores the exclusion in SQL, marks the document as problematic, and deletes the targeted content from Elasticsearch.

---

### `save_search_review`

Save a system-level search review with observations and learnings.

| Parameter | Type | Description |
|-----------|------|-------------|
| `title` | string (optional) | Short title; auto-generated from outcome + summary if omitted |
| `search_goal` | string | What the model was trying to find, validate, or learn |
| `outcome` | `"found"`, `"partially_found"`, `"not_found"`, `"blocked"`, `"inconclusive"` | Search result classification |
| `target_indexes` | string[] (optional) | Elasticsearch indices this review applies to |
| `categories` | string[] | One or more of: `coverage`, `ranking`, `filtering`, `chunking`, `metadata`, `index_selection`, `freshness`, `quality`, `other` |
| `summary` | string | Short system-level review |
| `learnings` | string (optional) | Durable learnings for future searches |
| `missing_or_weaknesses` | string (optional) | What seemed missing or weak |
| `suggested_changes` | string (optional) | Improvement suggestions |
| `remarks` | string (optional) | Extra operational remarks |
| `metadata` | object (optional) | Structured context (query text, filters, result counts) |

At least one of `learnings`, `missing_or_weaknesses`, `suggested_changes`, or `remarks` must be provided. Posts to the Index Manager at `POST /api/search-reviews`.

## File Structure

```
src/
  index.ts                  Server entry point, transport setup, tool registration
  es-client.ts              Lazy Elasticsearch client singleton
  embedding-client.ts       Azure OpenAI embedding client (text-embedding-3-small)
  query-parser.ts           Unified query DSL parser (K:/S: blocks, weights, plain text)
  query-executor.ts         Elasticsearch query builder (keyword, semantic, hybrid via RRF)
  chunk-utils.ts            Document chunk tree builder and navigation helpers
  index-manager-client.ts   HTTP client for the Index Manager API (exclusions, reviews)
  tools/
    discover-index.ts       discover_index tool (index listing and field schema)
    search.ts               search tool (query DSL + filters + pagination)
    explore-chunks.ts       explore_chunks tool (tree, context, read, breadcrumb)
    mark-search-exclusion.ts  mark_search_exclusion tool (quality exclusions)
    save-search-review.ts   save_search_review tool (system-level reviews)
tests/
  query-executor.test.ts    Tests for search execution, field routing, dimension checks
  chunk-utils.test.ts       Tests for tree building, breadcrumb resolution
  mark-search-exclusion.test.ts  Tests for exclusion validation and payload building
  save-search-review.test.ts     Tests for review validation and payload building
  index-manager-client.test.ts   Tests for error formatting and timeout handling
```

## Environment Variables

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `ELASTICSEARCH_URL` | Yes | -- | Elasticsearch endpoint URL |
| `ELASTICSEARCH_USERNAME` | No | -- | Basic auth username |
| `ELASTICSEARCH_PASSWORD` | No | -- | Basic auth password |
| `AZURE_OPENAI_ENDPOINT` | For semantic search | -- | Azure OpenAI endpoint |
| `AZURE_OPENAI_API_KEY` or `OPENAI_API_KEY` | For semantic search | -- | Azure OpenAI API key |
| `EMBEDDING_MODEL` | No | `text-embedding-3-small` | Azure OpenAI deployment name for embeddings |
| `ES_INDEX_NAME` | No | `nda_documents_hq_d1536` | Default Elasticsearch index |
| `INDEX_MANAGER_URL` | For exclusions and reviews | `http://localhost:3000` | Index Manager API base URL |
| `MCP_HTTP_PORT` | No | stdio if unset | Set to a port number to enable HTTP transport |
| `MCP_AUTH_TOKEN` | No | open access | Bearer token for HTTP mode authentication |

## Deployment

### Docker (HTTP mode)

The included Dockerfile builds a Node.js 22 Alpine image. In production it runs as an Azure Container App.

```bash
docker build -t search-mcp .
docker run -p 8000:8000 \
  -e ELASTICSEARCH_URL=https://... \
  -e ELASTICSEARCH_USERNAME=... \
  -e ELASTICSEARCH_PASSWORD=... \
  -e AZURE_OPENAI_ENDPOINT=https://... \
  -e AZURE_OPENAI_API_KEY=... \
  -e MCP_AUTH_TOKEN=... \
  search-mcp
```

The container exposes port 8000 by default. The `/health` endpoint is unauthenticated (used by Container Apps health probes). The `/mcp` endpoint handles MCP protocol messages and requires a Bearer token when `MCP_AUTH_TOKEN` is set.

### Adding to Claude Code

Register the deployed HTTP server:

```bash
claude mcp add search-mcp \
  --transport http \
  "https://<container-app-fqdn>/mcp" \
  --header "Authorization: Bearer <token>"
```

### Adding to Claude Desktop

For local stdio mode, add to your Claude Desktop MCP configuration:

```json
{
  "mcpServers": {
    "search-mcp": {
      "command": "npx",
      "args": ["tsx", "src/index.ts"],
      "cwd": "/path/to/applications/search_mcp",
      "env": {
        "ELASTICSEARCH_URL": "https://...",
        "ELASTICSEARCH_USERNAME": "...",
        "ELASTICSEARCH_PASSWORD": "..."
      }
    }
  }
}
```

## Local Development

### Prerequisites

- Node.js 22+
- npm

### Setup

```bash
npm install
```

### Run (stdio mode)

```bash
npm start
```

This starts the server on stdio, suitable for connecting via Claude Desktop or Claude Code with a local transport.

### Run (HTTP mode)

```bash
MCP_HTTP_PORT=8000 npm start
```

### Type checking

```bash
npm run typecheck
```

### Tests

```bash
npm test
```

Tests use the Node.js built-in test runner (`node --test`) with `tsx` for TypeScript support. No external test framework is needed.

## Dependencies

| Package | Purpose |
|---------|---------|
| `@modelcontextprotocol/sdk` | MCP server framework (stdio + Streamable HTTP transports) |
| `@elastic/elasticsearch` | Elasticsearch client (v9) |
| `openai` | Azure OpenAI client for embedding generation |
| `zod` | Schema validation for tool parameters |
| `tsx` (dev) | TypeScript execution without a build step |
| `typescript` (dev) | Type checking |
