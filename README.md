# RUP AI Search

An end-to-end document intelligence platform that ingests documents from a corporate DMS, processes them through a modular AI pipeline (extraction, field extraction, chunking, anonymisation, embedding), and indexes the results into Elasticsearch for hybrid keyword/semantic search. Built on Azure with Terraform, deployed via GitOps.

## Core Philosophy

### Agent-native by design

This platform is built for AI agents to operate, not just for humans to click through. The entire system -- from pipeline rules to search quality management -- is exposed as structured tool interfaces that agents can reason about and act on autonomously. The goal: **zero human effort for document processing at scale**. An agent can write a rule that selects documents matching a complex SQL predicate, configure per-step processing parameters (which LLM, which chunk strategy, which index), sync it to evaluate against the full corpus, monitor results, and refine -- all through the same MCP tools, without touching code or infrastructure.

This works because of a deliberate architectural choice: **everything that matters is observable and mutable through data, not code**. Pipeline rules are SQL rows with JSON configuration, not hardcoded logic. Every pipeline output is a queryable table. Every transformation an agent applies through the `pipe_data` tool is a shell command piped through stdin/stdout -- the same composable Unix idiom that makes `grep | sed | jq` powerful. Agents are good at writing bash. This system leans into that.

### Pipeline steps are data, not code

The processing pipeline is a SQL-driven DAG where steps, dependencies, and rules are rows in tables -- not hardcoded workflows. Adding a new processing step means inserting a row into `pipeline_steps` and wiring up dependencies in `pipeline_step_dependencies`. Deciding which documents flow through which steps is a matter of writing SQL rules in `pipeline_rules`, not changing application code. This makes the pipeline queryable, auditable, and reconfigurable without redeployment.

### Radical modularity enables radical customisation

Every document can have completely different processing. One rule might send contracts through LLM chunking with a custom prompt, field extraction for 8 metadata fields, and anonymisation before indexing. Another rule might send invoices through fixed 30-line chunking with no field extraction. A third might use a different LLM provider entirely. All of this is per-rule `step_config` JSON -- no code changes, no deployments, no human in the loop. An agent that understands the document corpus can craft rules that a human would spend days designing.

### Workers are stateless queue consumers

Every pipeline worker follows the same pattern: poll an Azure Storage Queue, load data from SQL, do work, write results back, mark the step as done. A SQL trigger evaluates downstream dependencies and enqueues the next eligible steps automatically. Workers scale to zero when idle and wake on demand via KEDA.

### Infrastructure is code, secrets are not

All Azure resources are managed by Terraform with GitOps automation (plan on PR, apply on merge). Secret values are seeded via CLI into Azure Key Vault and never appear in Terraform state, `.tfvars`, or git. Services reference secrets by URI.

## Architecture

```
Corporate Network                          Azure (germanywestcentral)
-----------------                          -------------------------

LEXDB01 (MSSQL)                            Azure SQL (datamanager)
LexApp01 (SMB)                                  |
      |                                         |  document_metadata_all
      | VPN tunnel (WireGuard)                  |  document_step_state
      v                                         |  pipeline_queue
VPN Gateway VM                                  |  pipeline_rules
  sync-daemon ──── blob sync ──────────► Azure Blob Storage (stpdatadump)
       |                                        |
       +──── SQL MERGE ────────────────► document_metadata_all
                                                |
                                         pipeline rules (sp_sync_all_rules)
                                                |
                                         pipeline_queue
                                                |
                                    +-----------+-----------+
                                    |                       |
                              SQL trigger              pipeline bridge
                           (trg_step_state_          (Azure Function,
                            enqueue)                  daily reconciliation)
                                    |                       |
                                    v                       v
                              Azure Storage Queues
                              (per-step: extraction-tasks,
                               chunking-tasks, embedding-tasks, ...)
                                    |
          +--------+--------+-------+-------+--------+---------+
          |        |        |       |       |        |         |
       extract   field    chunk   embed   anon    index     (future
       worker   extract  worker  worker  worker  worker     steps)
          |     worker     |       |       |       |
          v        v       v       v       v       v
       extraction  field   chunking embedding anon  indexing
       _outputs    _extr   _outputs _outputs  _out  _outputs
                   _outputs                   puts
                                                       |
                                                       v
                                               Elasticsearch
                                               (Serverless)
                                                       |
                                    +------------------+------------------+
                                    |                                     |
                              Search Interface                     Search MCP
                              (Next.js web UI)                    (AI agent tools)
                                    |
                              Index Manager
                              (pipeline control plane)
                                    |
                              Pipeline MCP
                              (AI agent pipeline tools)
```

## How Agents Operate This Platform

A typical agent workflow, end to end, with no human involvement:

```
1. UNDERSTAND THE CORPUS
   describe_schema(scope: "tables", detail: "basic")
   explore_data(query: "SELECT extension, COUNT(*) FROM document_metadata GROUP BY extension")
   explore_data(query: "SELECT dossier_name, COUNT(*) FROM document_metadata GROUP BY dossier_name ORDER BY 2 DESC")

2. DESIGN A RULE
   get_step_schemas()                              -- learn what each step accepts
   get_guide(section: "field-extraction")           -- read the reference docs
   manage_rules(action: "create", rule: { ... })    -- write the rule

3. PREVIEW BEFORE COMMITTING
   operate_pipeline(action: "preview", match_sql: "SELECT dm.row_key FROM ...")
   -- "This rule matches 847 documents. Here are 10 samples."

4. SYNC AND PROCESS
   operate_pipeline(action: "sync")                 -- evaluate all rules, enqueue work
   -- Workers wake up, process documents, write results

5. MONITOR AND VERIFY
   explore_data(query: "SELECT step_id, is_done, error, COUNT(*) FROM document_step_state WHERE rule_id = 42 GROUP BY ...")
   pipe_data(table: "chunking_outputs", row_key: "doc_123", column: "content", command: "wc -l")
   search(query: "S:(confidentiality clause)", index: "german_contracts_v2")

6. REFINE
   manage_rules(action: "patch", rule_id: 42,
     field: "step_config", command: "jq '.chunking.rechunk_max_chunk_chars = 15000'")
   operate_pipeline(action: "rerun", rule_id: 42, steps: ["chunking", "embedding", "indexing"])

7. QUALITY MANAGEMENT
   mark_search_exclusion(doc_id: "doc_456", reason_kind: "low_quality", reason: "OCR artifacts")
   save_search_review(outcome: "partially_found", categories: ["chunking"],
     learnings: "Scanned PDFs need lower rechunk threshold for OCR noise")
   manage_knowledge(action: "create", kind: "optimization",
     content: "German NDAs: use clause-focused additional_prompt, 15k rechunk threshold")
```

Every step is auditable (SQL state, version history, knowledge entries), reversible (rollback rules, rerun steps), and observable (Sentry metrics, explore_data queries). The human role shifts from operating the pipeline to reviewing agent decisions and setting access boundaries.

## The Document Processing Pipeline

Documents flow through a five-step DAG. Each step is independent, queue-driven, and scales to zero:

```
extraction ──► field_extraction ──► chunking ──► embedding ──► indexing
               (detect language,     (LLM or      (Azure        (Elasticsearch
                extract fields,       fixed-       OpenAI        bulk index,
                stop conditions)      split)       vectors)      language routing)
                                        ^
                                        |
                                  anonymisation
                                  (PII removal,
                                   optional)
```

**Hard dependencies** block execution: chunking cannot start until extraction completes. **Soft dependencies** are advisory: chunking can proceed without field extraction but will use the results if available. The indexing worker assembles the final document from all upstream outputs.

### Pipeline Steps

| Step | Worker | Input | Output | Key Capability |
|------|--------|-------|--------|----------------|
| **extraction** | `extraction_worker` + Tika sidecar | Document blobs (PDF, DOCX, etc.) | Plain text + metadata | Binary-to-text via Elastic Data Extraction Service |
| **field_extraction** | `field_extraction_worker` | Extracted text | Structured fields (JSON) | LLM-driven metadata extraction with stop conditions (e.g., filter by language) |
| **chunking** | `chunking_worker` | Extracted text | Hierarchical chunks with breadcrumbs | LLM-generated chunking templates, recursive rechunking, or simple fixed-line splitting |
| **anonymisation** | `anonymisation_worker_v2` | Chunks or raw text | Redacted text with cipher map | Two-pass: regex PII patterns + LLM entity extraction, German/EU legal focus |
| **embedding** | `embedding_worker` | Chunks | Dense vectors (float arrays) | Azure OpenAI `text-embedding-3-small`, adaptive rate limiting |
| **indexing** | `indexing_worker` | Chunks + vectors + metadata + fields | Elasticsearch documents | Language detection, breadcrumb assembly, search exclusions |

### Pipeline Rules -- Where Agents Take Over

Rules are SQL WHERE clauses that select documents for processing. Each rule activates specific steps with per-step configuration -- which LLM to use, which chunk strategy, which fields to extract, which index to target, and dozens of other parameters. Rules are managed through the Index Manager UI or, more importantly, through the **pipeline MCP server** where AI agents can create, preview, sync, and iterate on rules autonomously.

This is the key insight: **writing a pipeline rule is a natural language to SQL translation problem, and agents are very good at it**. An agent can explore the schema (`describe_schema`), understand what columns exist and what values they contain (`explore_data`), preview a rule against the live corpus to see what it would match (`operate_pipeline:preview`), create it (`manage_rules:create`), sync it to enqueue work (`operate_pipeline:sync`), monitor processing results (`explore_data`), and refine the rule or its step configuration if results aren't satisfactory.

```sql
-- Example: an agent creates this rule after exploring the corpus
-- and discovering that German contracts in the "Verträge" dossier
-- need LLM chunking with a custom prompt for legal clause structure
SELECT dm.row_key FROM document_metadata dm
WHERE dm.extension = '.pdf'
  AND dm.dossier_name LIKE '%Verträge%'
```

Each rule's `step_config` is a JSON object per step. An agent can configure completely different processing per rule:

```json
{
  "chunking": {
    "chunking_mode": "llm",
    "llm_provider": "azure",
    "llm_model": "gpt-5-nano",
    "additional_prompt": "This is a German NDA. Focus on clause boundaries.",
    "rechunk_max_chunk_chars": 20000,
    "custom_chunk_types": [
      {"name": "CLAUSE", "description": "A numbered legal clause"},
      {"name": "DEFINITION", "description": "A defined term with its definition"}
    ]
  },
  "field_extraction": {
    "fields": [
      {"name": "language", "data_type": "enum", "enum_options": [
        {"value": "de"}, {"value": "en"}, {"value": "other"}
      ], "stop_values": ["other"]},
      {"name": "contract_date", "data_type": "date"}
    ]
  },
  "indexing": {
    "index_name": "german_contracts_v2",
    "chunk_types": ["CLAUSE", "DEFINITION"],
    "include_field_extraction": true
  }
}
```

No code changes. No deployments. No human in the loop.

## Applications

### Pipeline Workers (Python, Azure Container Apps)

All six workers share a common architecture built on modules in `applications/shared/`:

- **Queue consumption**: `queue_worker.py` -- rolling slot-based polling with visibility renewal
- **Observability**: `pipeline_worker.py` -- Sentry transactions, duration metrics, success/error counters
- **Rate limiting**: `rate_limiter.py` -- adaptive header-driven pacing for LLM APIs
- **Health probes**: `health_probe.py` -- TCP listener for Container Apps startup probes
- **Resource metrics**: `resource_metrics.py` -- background CPU/memory/disk gauges via stdlib

Each worker runs as a Docker container with ODBC Driver 18 for SQL Server, authenticates via managed identity, and copies only the shared modules it needs at build time via BuildKit named contexts.

### Pipeline Bridge (Python, Azure Function App)

The `pipeline_bridge` is an Azure Function (Flex Consumption / FC1) that bridges SQL triggers to Azure Storage Queues. When a SQL trigger fires on `document_step_state`, it inserts ready work items into `pipeline_queue` and sends a wakeup signal. The bridge drains the queue in batches of 500 with row-level locking and dispatches messages to per-step worker queues. A daily reconciliation timer catches any missed items.

### Sync Daemon (Python, systemd on VPN Gateway VM)

The entry point for all document data. Runs on a VPN gateway VM bridging the corporate network to Azure. Uses a two-phase design:

1. **Poll**: Queries the corporate DMS database every 5 minutes, buffering changes in local SQLite.
2. **Push**: When thresholds are met (50+ docs or 15+ minutes old), uploads document files to Azure Blob Storage and MERGEs metadata into `document_metadata_all`.

### Chunking Service (Python, multiple components)

Three chunking approaches in one service:

- **Fixed mode**: Simple N-line splitting, no LLM calls. Cost-free baseline.
- **Agentic/LLM mode**: An LLM generates a `ChunkingTemplate` describing how to split the document hierarchically. Templates are validated and can trigger automatic retries with structured feedback. Oversized chunks are recursively re-chunked.
- **Line Hierarchy Chunker**: Breadth-first, level-by-level hierarchy discovery. More robust for deeply nested documents.

Per-rule configuration allows different documents to use different chunking strategies, models, and parameters.

### Index Manager (TypeScript/Next.js, Azure Container App)

The pipeline control plane. Provides a browser-based UI for:

- Dashboard with aggregate pipeline statistics
- Document explorer with per-step state
- Rule management (CRUD, version history, rollback, dry-run preview)
- Pipeline operations (sync, rerun, rerun errors, wake bridge)
- Search exclusions and quality reviews
- Agent knowledge store

Also exposes a comprehensive REST API consumed by the pipeline MCP server.

### Search Interface (TypeScript/Next.js, Azure Container App)

A hybrid search UI over hierarchically chunked documents in Elasticsearch:

- **Keyword search**: Elasticsearch `query_string` syntax with language-specific field routing
- **Semantic search**: Azure OpenAI embeddings for kNN vector search
- **Hybrid search**: Reciprocal Rank Fusion (RRF) with configurable keyword/semantic weights
- **Unified query DSL**: `K:(term)`, `S:(concept)`, `3*K:(term) S:(concept)`, or plain text for equal-weight hybrid
- Auto-generated filters from index mappings, three-panel chunk hierarchy viewer, keyboard navigation

### MCP Servers -- The Agent Operating Interface (TypeScript, Azure Container Apps)

Two Model Context Protocol servers give AI agents full operational control over the platform. Both support stdio (for Claude Desktop/Code) and HTTP transports (for deployment as Container Apps).

**Pipeline MCP** (`index_manager/mcp-server/`) -- the agent's control plane:

| Tool | What an agent does with it |
|------|---------------------------|
| `describe_schema` | Understand the database: tables, columns, types, foreign keys. Token-efficient -- agents can start broad and drill into specific tables. |
| `explore_data` | Run read-only SQL against the pipeline database. Supports auto-JOIN mode that transparently joins `document_metadata` with all pipeline output tables. The agent can inspect any document's journey through the pipeline. |
| `manage_rules` | Full CRUD for pipeline rules. Create rules with `match_sql` + `step_config`. **Patch action** lets agents transform existing rules via shell commands (e.g., `jq '.chunking.rechunk_max_chunk_chars = 15000'` to tweak config). |
| `operate_pipeline` | Preview rules (dry-run), sync (evaluate all rules and enqueue), rerun steps, retry errors. The agent can iterate: create rule, preview, adjust, sync, monitor. |
| `manage_search_index` | Delete an Elasticsearch index without deleting pipeline rules, SQL state, or worker infrastructure. Useful for index resets and rebuilds. |
| `pipe_data` | Inspect and transform pipeline output data by piping cell values through bash commands. `echo $value | head -5`, `echo $value | jq .`, `echo $value | wc -w`. Supports batch mode (up to 20 documents) and `write_back` to save transformations to allowlisted columns. |
| `get_step_schemas` | Machine-readable schemas for every step's configuration. The agent knows exactly what fields are available, what types they expect, and what defaults apply. |
| `manage_knowledge` | Persistent memory for agents: save learnings ("German NDAs chunk better with clause-focused prompts"), optimization suggestions, and rule-linked notes. Full-text searchable across conversations. |
| `get_guide` | Fetch the rule-builder guide with section filtering -- a comprehensive reference the agent can consult mid-task. |

**Search MCP** (`search_mcp/`) -- the agent's quality assurance interface:

| Tool | What an agent does with it |
|------|---------------------------|
| `search` | Execute hybrid keyword/semantic searches with the same DSL as the web UI. Test whether pipeline output actually produces good search results. |
| `discover_index` | List indices, inspect field schemas, see facet distributions. Understand what's in the search index before querying. |
| `explore_chunks` | Navigate a document's chunk hierarchy: tree view, context (parent/siblings/children), read full content, breadcrumb trail. Verify chunking quality at the document level. |
| `mark_search_exclusion` | Flag documents or chunks as low-quality or irrelevant. The Index Manager deletes them from Elasticsearch and marks them in SQL for audit. |
| `save_search_review` | Save structured observations about search quality: what worked, what's missing, suggested improvements. Builds a durable knowledge base about index quality over time. |

The `pipe_data` tool deserves special emphasis. It turns every piece of pipeline data into something an agent can inspect, transform, and fix using standard Unix tools. An agent debugging chunking quality can `pipe_data` a document's chunks through `wc -l` to check sizes, through `grep -c "Section"` to count section headers, or through `jq` to inspect the chunking template. With `write_back`, it can fix a malformed field extraction output or patch a step config -- all auditable, all reversible, all through the same composable shell interface that agents already understand.

Three access levels (`viewer`, `operator`, `admin`) provide graduated trust: a viewer agent can explore and understand; an operator agent can also trigger processing; an admin agent has full write access.

### Workspace System (Python + Go, Azure Container Apps + Jobs)

Isolated, git-backed work environments for AI agents. Each workspace is scoped to a task and contains skills, memories, and reference documents. Sessions are ephemeral -- an agent connects, performs work, and results are committed to a git branch and auto-merged on close.

- **Orchestrator**: FastAPI service managing sessions, tasks, tokens, and branch merges
- **Worker**: Container App Job that clones repos, runs commands via WebSocket relay, and pushes changes
- **CLI (`ws`)**: Go binary for terminal interaction (login, start, exec, done, shell)
- **Search**: Go binary for local full-text and vector search over workspace content (SQLite + FTS5 + embeddings)

## Infrastructure

All resources are in **germanywestcentral** under a single resource group, managed by Terraform with AzureRM, AzAPI, AzureAD, and Elastic Cloud providers. GitHub Actions authenticates via OIDC (no stored secrets).

### Key Resources

| Resource | Purpose |
|----------|---------|
| **VNet** (10.0.0.0/16) | Three subnets: private-endpoints, container-apps, functions |
| **Container Apps Environment** | Hosts all application containers with KEDA autoscaling |
| **Azure SQL** (Serverless GP_S_Gen5_4) | Central `datamanager` database (38 migration scripts) |
| **Key Vault** (`kvapp-rup-ai-search-dev`) | RBAC-based, secret URIs referenced by apps |
| **Container Registry** (`crrupaisearchdev`) | Docker images built on GH Actions runners |
| **AI Services** | OpenAI model deployments (gpt-5-nano, gpt-5-mini, text-embedding-3-small) |
| **Pipeline Storage** (`stpipelinerupdev`) | Azure Storage Queues + file shares |
| **Client Storage** (`stpdatadump`) | Corporate document blobs, accessed via private endpoint |
| **Elasticsearch** (Serverless) | Search index via Elastic Cloud |
| **VPN Gateway VM** | WireGuard tunnel to corporate network, runs sync-daemon |
| **Function App** (FC1 Flex Consumption) | Pipeline bridge, VNet-integrated |

### Feature Flags

Most subsystems are gated behind `enable_*` Terraform variables, allowing incremental activation:

```hcl
enable_extraction_pipeline = true   # All 6 pipeline workers + queues
enable_mssql               = true   # Azure SQL Serverless
enable_function_app        = true   # Pipeline bridge
enable_ai_foundry          = true   # AI Hub + model deployments
enable_workspace           = true   # Workspace system
enable_vpn_gateway         = true   # Corporate network bridge
enable_search_interface    = true   # Search UI + Search MCP
enable_index_manager       = true   # Pipeline control plane
enable_sentry              = true   # Error tracking
```

### Terraform Modules

```
infrastructure/modules/
  networking/          VNet, subnets, NSGs, private DNS zones
  container-apps/      CA Environment + app definitions (map-driven)
  container-registry/  ACR (Basic SKU)
  key-vault/           RBAC-based secrets management
  mssql/               Azure SQL Serverless + 38 migration scripts
  ai-search/           Azure AI Search (currently disabled)
  ai-foundry/          AI Hub + Services + OpenAI model deployments
  elasticsearch/       Elastic Cloud ES Serverless
  function-app/        FC1 Flex Consumption (pipeline bridge)
  storage-account/     Pipeline queues, client data, workspace files
  vpn-gateway/         WireGuard VM + cloud-init provisioning
  workspace/           CA orchestrator + CA Jobs for workspace system
  entra-auth/          Entra ID app registration for Easy Auth
```

## Repository Structure

```
rup_ai_search/
├── .github/workflows/              # CI/CD
│   ├── terraform-plan.yml          #   Plan on PR
│   ├── terraform-apply.yml         #   Apply on merge to main
│   ├── terraform-drift.yml         #   Daily drift detection
│   ├── build-deploy-app.yml        #   Reusable: build + push + update CA
│   ├── deploy-function-app.yml     #   Reusable: Function App deploy
│   └── deploy-*.yml                #   Per-app caller workflows
│
├── infrastructure/
│   ├── bootstrap/                  # One-time Azure + GitHub OIDC setup
│   ├── modules/                    # Reusable Terraform modules
│   └── environments/
│       └── dev/                    # Active environment (main.tf, variables.tf, etc.)
│
├── applications/
│   ├── shared/                     # Shared Python modules (copied into Docker images)
│   ├── sync-daemon/                # Corporate DB sync (systemd on VPN VM)
│   ├── extraction_worker/          # Step 1: binary-to-text (+ Tika sidecar)
│   ├── field_extraction_worker/    # Step 2: LLM metadata extraction
│   ├── chunking/                   # Step 3: hierarchical chunking (3 strategies)
│   │   ├── chunking_worker/        #   Production queue worker
│   │   ├── agentic_chunker/        #   LLM template-based chunker + API
│   │   └── line_hierarchy_chunker/ #   Breadth-first alternative chunker
│   ├── embedding_worker/           # Step 4: vector embeddings
│   ├── anonymisation_worker_v2/    # Step 4b: PII removal (optional)
│   ├── indexing_worker/            # Step 5: Elasticsearch bulk indexing
│   ├── functions/                  # Azure Functions (pipeline bridge)
│   ├── index_manager/              # Pipeline control plane (Next.js + MCP)
│   ├── search_interface/           # Search UI (Next.js)
│   ├── search_mcp/                 # Search MCP server (standalone)
│   ├── workspace/                  # Workspace system (orchestrator + worker + CLI + search)
│   ├── data_manager/               # Historical migration scripts (reference only)
│   └── scripts/                    # One-off operational scripts
│
└── external_docs/                  # Vendored reference documentation
```

## GitOps Workflow

```
Create PR  -->  Terraform Plan (auto)  -->  Review  -->  Merge  -->  Apply (auto)
                                                                        |
                                                              Deploy workflows
                                                              (path-filtered,
                                                               per-app)
```

1. **Pull Request**: Terraform plan runs automatically and posts the result as a PR comment.
2. **Merge to main**: Terraform apply runs automatically. App deploy workflows trigger based on path filters.
3. **Drift Detection**: Runs daily, creates a GitHub issue if infrastructure drift is found.

**Deployment order matters**: Terraform creates Container Apps with placeholder images. Deploy workflows push real images. Never run them simultaneously.

## Quick Start

### Prerequisites

- [Azure CLI](https://aka.ms/installazurecli)
- [GitHub CLI](https://cli.github.com/)
- [Terraform](https://developer.hashicorp.com/terraform/install) >= 1.8.0

### Bootstrap (first time only)

```bash
az login && gh auth login

cd infrastructure/bootstrap
./01-bootstrap-azure.sh    # Terraform state storage
./02-bootstrap-github.sh   # GitHub OIDC federation
```

### Deploy Infrastructure

```bash
cd infrastructure/environments/dev
terraform init
terraform plan
terraform apply
```

### Seed Secrets

```bash
az keyvault secret set --vault-name kvapp-rup-ai-search-dev \
  --name my-secret --value "the-value"
```

### Adding a Secret to a Container App

Three changes in `infrastructure/environments/dev/main.tf`:

1. Register the name: `module "key_vault" { secret_names = [..., "my-secret"] }`
2. Reference the URI: `keyvault_secrets = { my-secret = module.key_vault.secret_uris["my-secret"] }`
3. Map to env var: `secret_env = { MY_SECRET = "my-secret" }`

Then `terraform apply` + `az keyvault secret set ...`.

## Database Schema

The central `datamanager` database (38 migrations in `infrastructure/modules/mssql/migrations/`) holds all pipeline state:

| Table | Purpose |
|-------|---------|
| `document_metadata_all` | Base table with all document metadata (active + inactive) |
| `document_metadata` | View filtering to `is_active = 1` -- used by all consumers except sync-daemon |
| `document_system_state` | System-level state: `index_status`, `first_seen_at`, `last_synced_at`, `blob_exists` |
| `pipeline_steps` | Step registry (id, queue name, display order) |
| `pipeline_step_dependencies` | DAG edges with hard/soft dependency flag |
| `pipeline_rules` / `pipeline_rule_steps` | Rule definitions and per-step configuration |
| `document_step_state` | Per-document, per-step state: `should_run`, `is_done`, `error`, `stopped`, `config` |
| `pipeline_queue` | Unified staging table for the bridge function |
| `extraction_outputs` | Extracted text + metadata from Tika |
| `field_extraction_outputs` | LLM-extracted structured fields |
| `chunking_runs` / `chunking_outputs` | Chunking templates and individual chunks |
| `embedding_runs` / `embedding_outputs` | Embedding model info and vectors (VARBINARY) |
| `anonymisation_runs` / `anonymisation_outputs` | Cipher maps and redacted chunks |
| `indexing_outputs` | Elasticsearch indexing results |
| `document_search_exclusions` | Quality exclusions for search index content |

## Observability

All services use **Sentry** (`sentry-sdk >= 2.44.0` for Python, `@sentry/nextjs` for TypeScript) with the trace-connected metrics API. Pipeline workers emit per-step duration distributions, success/error counters, and resource usage gauges. LLM calls are instrumented with `gen_ai.*` span conventions. Application Insights provides supplementary monitoring for Azure Functions.

## Technology Stack

| Layer | Technology |
|-------|-----------|
| Pipeline workers | Python 3.11, pyodbc, Azure SDKs, OpenAI SDK, Sentry |
| Chunking LLM | OpenAI-compatible API (GPT, Qwen), structured output |
| Web applications | Next.js 16, React 19, TypeScript, Tailwind CSS v4, shadcn/ui |
| MCP servers | `@modelcontextprotocol/sdk`, TypeScript, Zod |
| Workspace CLI | Go 1.23, Cobra |
| Search | Elasticsearch Serverless, Azure OpenAI embeddings |
| Database | Azure SQL Serverless (MSSQL) |
| Infrastructure | Terraform (AzureRM, AzAPI, AzureAD, Elastic Cloud) |
| CI/CD | GitHub Actions with OIDC, path-filtered deploys |
| Secrets | Azure Key Vault (RBAC), CLI-seeded |
| Networking | VNet, private endpoints, WireGuard VPN |
| Container runtime | Azure Container Apps (KEDA scaling), Container App Jobs |
| Serverless compute | Azure Functions Flex Consumption (FC1) |
