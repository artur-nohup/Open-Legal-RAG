# Search Interface

A Next.js web application providing a search UI over hierarchically chunked documents stored in Elasticsearch. Part of the Open Legal RAG platform.

The interface supports hybrid search (keyword + semantic via vector embeddings), dynamic faceted filtering, and a three-panel layout for navigating document chunk hierarchies. A companion MCP (Model Context Protocol) server ships alongside it, exposing the same search and navigation capabilities to AI agents.

---

## Architecture

```
Browser
  |
  v
Next.js App (standalone, port 3000)
  |
  +-- API Routes (server-side)
  |     |
  |     +-- /api/search            POST   Hybrid search (keyword / semantic / RRF)
  |     +-- /api/search/indices    GET    List Elasticsearch indices
  |     +-- /api/search/indices/[indexName]/mapping  GET  Field schema + filter config
  |     +-- /api/search/documents/[docId]  GET  All chunks for a document
  |     +-- /api/health            GET    Liveness probe
  |     |
  |     +-- Elasticsearch (via @elastic/elasticsearch)
  |     +-- Azure OpenAI (embeddings for semantic leg)
  |
  +-- Client Components (browser-side)
        |
        +-- SearchBar       Search input, index selector, filter toggle
        +-- SearchResults    Scrollable list of ChunkCards
        +-- ChunkViewer      Full chunk content with breadcrumb + navigation
        +-- HierarchyTreePanel  Collapsible tree view of document structure
        +-- FilterPane       Drag-reorderable filter controls per field type
```

The MCP server (`mcp-server/`) is a separate Node.js process deployed as its own container app. It connects to the same Elasticsearch cluster and Azure OpenAI endpoint but runs independently, communicating over stdio or HTTP.

---

## Directory Structure

```
search_interface/
  Dockerfile                 Multi-stage Docker build (standalone output)
  package.json               Next.js 16, React 19, Tailwind v4
  next.config.ts             Standalone output mode, Sentry wrapping
  components.json            shadcn/ui configuration (new-york style)
  instrumentation.ts         Sentry server-side init (Node.js + Edge runtimes)
  instrumentation-client.ts  Sentry browser-side init

  src/
    app/
      page.tsx               Main page -- single-page search experience
      layout.tsx             Root layout (Geist fonts, TooltipProvider)
      global-error.tsx       Sentry error boundary
      globals.css            Tailwind base styles

      api/
        health/route.ts      Health check endpoint
        search/
          route.ts           POST -- core search API
          indices/
            route.ts         GET -- list indices
            [indexName]/
              mapping/
                route.ts     GET -- field mappings + filter config
          documents/
            [docId]/
              route.ts       GET -- fetch all chunks for a document

    lib/
      es-client.ts           Elasticsearch client singleton
      embedding-client.ts    Azure OpenAI embedding client
      search-client.ts       Browser-side search/document API wrapper
      query-parser.ts        Unified query DSL parser (K:/S:/plain text)
      filter-types.ts        Filter type definitions and helpers
      chunk-utils.ts         Flat-to-tree builder, chunk navigation logic
      types.ts               Core data types (ChunkOutput, SearchResult, etc.)
      utils.ts               Tailwind class merge utility (cn)

    components/
      search-bar.tsx         Unified bar: index selector + search input + filters
      search-results.tsx     Scrollable result list
      chunk-card.tsx         Individual search result card with highlights
      chunk-viewer.tsx       Full chunk content viewer with breadcrumb navigation
      hierarchy-tree-panel.tsx  Collapsible document structure tree
      index-selector.tsx     Elasticsearch index picker dropdown
      filter-pane.tsx        Drag-reorderable filter panel (dnd-kit)
      filters/
        checkbox-list-filter.tsx
        searchable-list-filter.tsx
        numeric-range-filter.tsx
        date-range-filter.tsx
        boolean-toggle-filter.tsx
      ui/                    shadcn/ui primitives (button, card, badge, etc.)

  mcp-server/                MCP server sub-component (separate process)
    package.json             Standalone Node.js package
    tsconfig.json            TypeScript config (ES2022, Node16 modules)
    src/
      index.ts               Server entrypoint (stdio or HTTP transport)
      es-client.ts           Elasticsearch client singleton
      embedding-client.ts    Azure OpenAI embedding client
      query-parser.ts        Query DSL parser (shared logic, separate copy)
      query-executor.ts      Search execution: keyword, semantic, hybrid (RRF)
      chunk-utils.ts         Document chunk tree builder + navigation
      tools/
        search.ts            "search" tool -- query DSL with filters + pagination
        discover-index.ts    "discover_index" tool -- list/describe indices
        explore-chunks.ts    "explore_chunks" tool -- tree/context/read/breadcrumb
    tests/
      chunk-utils.test.ts    Unit tests for chunk tree logic
      query-executor.test.ts Unit tests for search execution
```

---

## Search Modes

The application implements a unified query DSL that supports three search modes:

| Input | Mode | Behavior |
|---|---|---|
| `confidentiality` | Hybrid (1:1) | Runs as both keyword and semantic with equal weight, fused via RRF |
| `K:(confidentiality AND NOT disclosure)` | Keyword only | Elasticsearch `query_string` syntax |
| `S:(clause about protecting information)` | Semantic only | Text is embedded via Azure OpenAI, then used for kNN vector search |
| `3*K:(termination) S:(end of agreement)` | Weighted hybrid (3:1) | Keyword-heavy fusion via weighted RRF retrievers |

Keyword search targets `content`, `content_with_context`, and language-specific analyzed fields (`content_en`, `content_de`) with boosting. Language-specific fields are included or excluded based on active `document_language` filters.

Semantic search embeds the query text via Azure OpenAI (`text-embedding-3-small` by default) and runs a kNN search against the `content_vector` field. Vector dimension compatibility is checked at query time; if the index lacks a compatible vector field, hybrid mode falls back to keyword-only.

Hybrid mode uses Elasticsearch's RRF (Reciprocal Rank Fusion) retriever with configurable rank weighting.

---

## Environment Variables

### Next.js Application (server-side)

| Variable | Required | Description |
|---|---|---|
| `ELASTICSEARCH_URL` | Yes | Elasticsearch cluster URL |
| `ELASTICSEARCH_USERNAME` | No | Basic auth username |
| `ELASTICSEARCH_PASSWORD` | No | Basic auth password |
| `AZURE_OPENAI_ENDPOINT` | For semantic search | Azure OpenAI service endpoint |
| `AZURE_OPENAI_API_KEY` or `OPENAI_API_KEY` | For semantic search | API key for embeddings |
| `EMBEDDING_MODEL` | No | Model deployment name (default: `text-embedding-3-small`) |
| `ES_INDEX_NAME` | No | Default index name (default: `nda_documents_hq_d1536`) |
| `NEXT_PUBLIC_SENTRY_DSN` | No | Sentry DSN for error reporting |
| `SENTRY_ENVIRONMENT` | No | Sentry environment tag (default: `dev`) |

### Client-side (NEXT_PUBLIC_)

| Variable | Description |
|---|---|
| `NEXT_PUBLIC_ES_INDEX_NAME` | Pre-selected index on page load |

### MCP Server

| Variable | Required | Description |
|---|---|---|
| `ELASTICSEARCH_URL` | Yes | Elasticsearch cluster URL |
| `ELASTICSEARCH_USERNAME` | No | Basic auth username |
| `ELASTICSEARCH_PASSWORD` | No | Basic auth password |
| `AZURE_OPENAI_ENDPOINT` | For semantic search | Azure OpenAI service endpoint |
| `AZURE_OPENAI_API_KEY` | For semantic search | API key for embeddings |
| `EMBEDDING_MODEL` | No | Model deployment name (default: `text-embedding-3-small`) |
| `ES_INDEX_NAME` | No | Default index for tools (default: `nda_documents_hq_d1536`) |
| `MCP_HTTP_PORT` | No | If set, starts HTTP transport on this port; otherwise uses stdio |

---

## Deployment

### Docker

The Dockerfile uses a multi-stage build on `node:22-alpine`:

1. **deps** -- installs production dependencies via `npm ci`
2. **builder** -- copies source, runs `npm run build` (Next.js standalone output)
3. **runner** -- copies only the standalone server, static files, and public assets; runs as non-root `nextjs` user on port 3000

```bash
docker build -t search-interface .
docker run -p 3000:3000 --env-file .env.local search-interface
```

### Azure Container App

The application is deployed as an Azure Container App via the reusable `build-deploy-app.yml` GitHub Actions workflow. Deployment is triggered automatically on pushes to `main` that modify files under `applications/search_interface/`, or manually via `workflow_dispatch`.

Terraform configuration in `infrastructure/environments/dev/main.tf`:
- Container app name: `search-interface`
- Resources: 0.5 vCPU, 1 GiB memory
- Scaling: 0 to N replicas (configurable via `search_interface_max_replicas`), based on HTTP request concurrency
- Ingress: external, port 3000
- Secrets sourced from Azure Key Vault via managed identity (Elasticsearch credentials, OpenAI API key)

The MCP server is deployed as a separate container app (`search-mcp`) with its own resources (0.25 vCPU, 0.5 GiB) and HTTP ingress on port 8000.

Deployment is gated behind `var.enable_search_interface` in Terraform.

---

## MCP Server

The `mcp-server/` directory contains a standalone Model Context Protocol server that exposes three tools for AI agent integration:

### Tools

**`discover_index`** -- List available Elasticsearch indices or describe a specific index's field schema, filter types, facet values, and numeric/date bounds.

**`search`** -- Execute searches using the unified query DSL. Supports the same keyword/semantic/hybrid modes as the web UI, plus field filters and cursor-based pagination.

**`explore_chunks`** -- Navigate a document's chunk hierarchy:
- `tree` -- Full document structure as a flat list
- `context` -- Parent, siblings, and children of a target chunk
- `read` -- Full content of a chunk with adjacent siblings
- `breadcrumb` -- Heading trail from document root to a target chunk

### Transports

- **stdio** (default): For direct integration with Claude Desktop, Claude Code, or similar MCP hosts
- **HTTP**: Set `MCP_HTTP_PORT` to start a Streamable HTTP server with session management at `/mcp`

### Running Locally

```bash
cd mcp-server
npm install
npm start                           # stdio mode
MCP_HTTP_PORT=8000 npm start        # HTTP mode
```

### Tests

```bash
cd mcp-server
npm test
```

---

## Local Development

### Prerequisites

- Node.js 22+
- Access to an Elasticsearch cluster with chunked document indices
- Azure OpenAI endpoint with an embedding model deployment (for semantic search)

### Setup

```bash
# Install dependencies
npm install

# Create .env.local with required variables (see Environment Variables above)
cp .env.local.example .env.local  # if available, or create manually

# Start development server
npm run dev
```

The application starts at `http://localhost:3000`.

### Key Commands

| Command | Description |
|---|---|
| `npm run dev` | Start Next.js dev server with hot reload |
| `npm run build` | Production build (standalone output) |
| `npm run start` | Start production server |
| `npm run lint` | Run ESLint |

---

## UI Components

The interface uses [shadcn/ui](https://ui.shadcn.com/) (new-york style) built on Radix UI primitives, styled with Tailwind CSS v4. Icons are from Lucide React.

### Filter System

Filters are auto-generated from the Elasticsearch index mapping. The mapping API route inspects each field's type and returns appropriate filter configurations:

| ES Field Type | Filter Component | Behavior |
|---|---|---|
| `keyword` (cardinality <= 20) | Checkbox list | All values shown as checkboxes |
| `keyword` (cardinality > 20) | Searchable list | Type-ahead search within values |
| `integer`, `long`, `float`, etc. | Numeric range | Min/max slider with bounds from index stats |
| `date` | Date range | From/to date pickers with bounds from index stats |
| `boolean` | Toggle | On/off switch |

Filter order is drag-reorderable via dnd-kit and persisted to `localStorage`.

### Keyboard Navigation

- **Typing** anywhere (outside inputs) focuses the search bar
- **Shift+Arrow Up/Down** cycles through search results
- **Arrow keys** (when not in an input) navigate the document tree: Left = parent, Right = first child, Up/Down = siblings
- **Escape** closes the filter panel

---

## Observability

Error tracking is handled by Sentry (`@sentry/nextjs`). Sentry is initialized for both server-side (Node.js and Edge runtimes via `instrumentation.ts`) and client-side (`instrumentation-client.ts`). Trace sampling is set to 0 (errors only, no performance traces). The global error boundary in `global-error.tsx` reports uncaught errors to Sentry.

---

## Dependencies

### Next.js Application

| Package | Purpose |
|---|---|
| `next` 16.1.6 | React framework (App Router, standalone output) |
| `react` / `react-dom` 19.2.3 | UI rendering |
| `@elastic/elasticsearch` 9.x | Elasticsearch client |
| `openai` 6.x | Azure OpenAI client (embeddings) |
| `@sentry/nextjs` 10.x | Error tracking |
| `radix-ui` | Accessible UI primitives (via shadcn/ui) |
| `lucide-react` | Icon library |
| `@dnd-kit/core` + `@dnd-kit/sortable` | Drag-and-drop for filter reordering |
| `react-resizable-panels` | Three-panel resizable layout |
| `tailwindcss` v4 | Utility-first CSS |
| `class-variance-authority` + `tailwind-merge` | Variant-based component styling |

### MCP Server

| Package | Purpose |
|---|---|
| `@modelcontextprotocol/sdk` 1.x | MCP protocol implementation |
| `@elastic/elasticsearch` 9.x | Elasticsearch client |
| `openai` 6.x | Azure OpenAI client (embeddings) |
| `zod` 3.x | Schema validation for tool inputs |
| `tsx` | TypeScript execution (dev) |
