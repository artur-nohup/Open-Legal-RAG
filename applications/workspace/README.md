# Workspace System

The workspace system provides isolated, git-backed work environments for AI agents. Each workspace is scoped to a task and contains skills (instructions), memories (knowledge), and reference documents. Sessions are ephemeral -- an agent connects, performs work, and the results are committed to a git branch and auto-merged when the session closes.

## Components

```
workspace/
  cli/            Go CLI for interacting with workspaces from the terminal
  dashboard/      Python/FastAPI web UI for administration
  orchestrator/   Python/FastAPI service that manages sessions, tasks, and tokens
  search/         Go binary for indexing and searching workspace content
  worker/         Python service that runs inside each workspace session
```

### Orchestrator

The central service. It runs as an Azure Container App and exposes a REST API and a WebSocket endpoint.

**Responsibilities:**
- Session lifecycle management (create, poll, execute, close)
- Task CRUD backed by bare git repos on an Azure Files mount
- Skills and memories CRUD through git operations on bare repos
- Token management with task scoping, activation windows, and usage lifetimes
- Branch merge (fast-forward, clean merge, conflict detection)
- Launching worker Container App Jobs via the Azure SDK
- Authentication (Entra ID JWT, pre-minted bearer tokens, admin token)

**Key routes:**
- `POST /sessions` -- create a session (triggers a CA Job)
- `POST /sessions/{id}/exec` -- relay a command to the connected worker
- `DELETE /sessions/{id}` -- close a session (worker commits, pushes, auto-merge runs)
- `/tasks`, `/tasks/{id}/skills`, `/tasks/{id}/memories` -- task and content CRUD
- `/tokens` -- token management (admin only)
- `/merge/{task_id}` -- branch merge operations
- `/ws/worker/{session_id}` -- WebSocket endpoint for worker connections

**Entry point:** `main.py` (FastAPI, served by uvicorn on port 8000)

### Worker

Runs as an Azure Container App Job. Each session spawns one worker execution. The worker clones the task's bare git repo, creates a session branch, connects to the orchestrator via WebSocket, and executes bash commands sent by the CLI.

**Two modes (set via `MODE` env var):**
- `session` (default) -- full lifecycle: setup, WebSocket command loop, teardown (validate, re-index, git commit, push)
- `index` -- index-only: setup workspace, run search indexer, copy index back, exit

**Lifecycle:**
1. Clone bare repo from Azure Files, create `session/{id}` branch
2. Copy reference docs and pre-built search index to local disk
3. Enforce directory permissions (read-only for non-writable dirs, hide `task.toml`)
4. Connect to orchestrator WebSocket, start receiving commands
5. On shutdown: validate skills/memories, rebuild search index, commit changes, push branch
6. Orchestrator auto-merges the session branch into main

**Entry point:** `main.py` (asyncio)

**Build note:** The worker Dockerfile is a multi-stage build. Stage 1 compiles the search binary from the `search/` directory. Stage 2 is the Python worker image with the search binary copied in at `/usr/local/bin/search`.

### CLI (`ws`)

A Go command-line tool for end users. It communicates with the orchestrator REST API.

**Commands:**
```
ws login --server <url> [--token <t>]   Store credentials (~/.ws/config.json)
ws start --task <id>                    Start a session (waits for worker)
ws <command>                            Execute a bash command remotely
ws exec <command>                       Explicit form of the above
ws done                                 Close the session (commit + push + merge)
ws shell [--task <id>]                  Interactive prompt mode
ws tasks [search]                       List available tasks
ws skills [--task <id>]                 List skills for a task
ws memories [--task <id>]               List memories
ws guide [--task <id>]                  Show system and task guide
ws validate [--task <id>]               Validate frontmatter in skills/memories
```

**Authentication:** Supports Entra ID device code flow (`--tenant`, `--client-id`) or simple bearer token (`--token`). Config stored at `~/.ws/config.json`.

**Environment variable overrides:** `WS_TOKEN`, `WS_SERVER`, `WS_SESSION`.

### Search

A Go binary compiled into the worker image. It provides local full-text and vector search over workspace content, backed by a SQLite database (`.search.db`).

**Sub-commands:**
```
search index                     Index all indexable files in the workspace
search query <text>              Hybrid search (BM25 keyword + cosine vector)
search validate [file...]        Validate YAML frontmatter in skill/memory files
search new skill|memory <name>   Scaffold a new skill or memory file
```

**Indexing details:**
- Walks the workspace, chunks text files with a sliding window (~400 tokens, 80 token overlap)
- Computes SHA-256 hashes for deduplication (unchanged chunks skip re-embedding)
- Calls Azure OpenAI (`text-embedding-3-small`) for vector embeddings via managed identity
- Stores chunks, embeddings, and FTS5 index in SQLite
- Parses YAML frontmatter from skills/memories and stores structured metadata

**Query details:**
- BM25 keyword search via FTS5
- Vector search via cosine similarity against stored embeddings
- Hybrid fusion: 70% vector weight, 30% keyword weight

### Dashboard

A local web UI for administrators. It talks to the orchestrator API and renders Jinja2 templates.

**Pages:** sessions overview, task list, task creation, task content (skills/memories), validation results, token management, branch merge.

**Entry point:** `python -m dashboard` or `uvicorn main:app --reload` (port 8080)

## Architecture

```
  User                                   Azure
  ----                                   -----
                                        Azure Files
  ws CLI  ----HTTP/REST---->  Orchestrator  <--->  /mnt/ws-data/
    |                           |    ^                  |
    |                           |    |             bare git repos
    |                      (start    |             search.db files
    |                       CA Job)  |             reference docs
    |                           |    |             config/
    |                           v    |
    |                         Worker (CA Job)
    |                           |
    |                      clone repo -> /workspace/
    |                      WebSocket  ------+
    |                                       |
    +---HTTP POST /exec---> Orchestrator ---+
                            (relay via WS)
```

**Data flow for a session:**
1. CLI calls `POST /sessions` with a task ID
2. Orchestrator launches a Container App Job execution with `SESSION_ID` and `TASK_ID` env vars
3. Worker clones the task's bare git repo, creates a session branch, connects via WebSocket
4. CLI sends commands via `POST /sessions/{id}/exec`; orchestrator relays them to the worker over WebSocket; worker runs `bash -c` and returns stdout/stderr/exit_code
5. CLI calls `DELETE /sessions/{id}`; orchestrator sends shutdown to worker
6. Worker validates skills/memories, rebuilds search index, commits, pushes session branch
7. Orchestrator auto-merges the session branch into main

**Storage layout on Azure Files (`/mnt/ws-data/`):**
```
/mnt/ws-data/
  config/
    .tokens.json          Token store
    .guide.txt            System guide
  <task-id>/
    repo.git/             Bare git repository
    docs/                 Reference documents
    search.db             Pre-built search index
```

**Task repository structure (inside `repo.git`):**
```
task.toml                 Task configuration (description, guide, permissions)
skills/                   Instruction files (markdown with YAML frontmatter)
memories/                 Knowledge files (markdown with YAML frontmatter)
.gitignore                Excludes .search.db, reference/, .ws/
```

## Configuration

### Orchestrator Environment Variables

| Variable | Default | Description |
|---|---|---|
| `WS_DATA_MOUNT` | `/mnt/ws-data` | Azure Files mount point |
| `WS_ADMIN_TOKEN` | (none) | Admin authentication token |
| `WS_IDLE_TIMEOUT` | `1800` | Idle timeout in seconds (30 min) |
| `WS_MAX_DURATION` | `7200` | Max session duration in seconds (2 hr) |
| `WS_MAX_CONCURRENT` | `10` | Max concurrent active sessions |
| `RESOURCE_GROUP` | (required) | Azure resource group name |
| `JOB_NAME` | `ws-worker` | Container App Job name |
| `AZURE_SUBSCRIPTION_ID` | `REDACTED` | Azure subscription |
| `AZURE_TENANT_ID` | (none) | Entra ID tenant (for JWT validation) |
| `WS_ENTRA_CLIENT_ID` | (none) | App Registration client ID |
| `SENTRY_DSN` | (none) | Sentry DSN for error tracking |

### Worker Environment Variables

| Variable | Default | Description |
|---|---|---|
| `MODE` | `session` | `session` or `index` |
| `TASK_ID` | (required) | Task identifier |
| `SESSION_ID` | (required in session mode) | Session identifier |
| `ORCHESTRATOR_URL` | (required in session mode) | Orchestrator HTTPS URL |
| `WS_DATA_MOUNT` | `/mnt/ws-data` | Azure Files mount point |
| `AZURE_OPENAI_ENDPOINT` | `https://REDACTED.openai.azure.com` | Azure OpenAI endpoint for embeddings |
| `AZURE_OPENAI_API_KEY` | (none) | API key fallback for local development |
| `SENTRY_DSN` | (none) | Sentry DSN |

### CLI Environment Variables

| Variable | Description |
|---|---|
| `WS_TOKEN` | Bearer token (overrides config file) |
| `WS_SERVER` | Server URL (overrides config file) |
| `WS_SESSION` | Session ID (overrides config file) |

### Dashboard Environment Variables

| Variable | Default | Description |
|---|---|---|
| `WS_SERVER` | `http://localhost:8000` | Orchestrator URL |
| `WS_TOKEN` | (none) | Admin token for API access |

## Deployment

### Orchestrator

Deployed as an Azure Container App via the reusable `build-deploy-app.yml` workflow. Triggered on push to `main` when files in `applications/workspace/orchestrator/` or `applications/shared/sentry_config.py` / `resource_metrics.py` change. Can also be triggered manually via `workflow_dispatch`.

**Workflow:** `.github/workflows/deploy-ws-orchestrator.yml`

### Worker

Deployed as an Azure Container App Job. The build is a multi-stage Docker build that compiles the Go search binary in stage 1 and packages it alongside the Python worker in stage 2. Triggered on push to `main` when files in `applications/workspace/worker/` or `applications/workspace/search/` change.

**Workflow:** `.github/workflows/deploy-ws-worker.yml`

### CLI

Cross-compiled for 6 platforms (linux/darwin/windows, each amd64/arm64). Binaries and install scripts are uploaded to blob storage at `stworkspacerupdevrel/ws-releases`.

**Install:**
```bash
curl -fsSL https://stworkspacerupdevrel.blob.core.windows.net/ws-releases/install.sh | sh
```

### Dashboard

Not deployed to Azure. Run locally for administration.

## Dependencies

### Orchestrator (Python 3.11)

- fastapi, uvicorn, pydantic -- web framework
- azure-identity, azure-mgmt-appcontainers -- CA Job management
- websockets -- worker WebSocket connections
- PyJWT[crypto] -- Entra ID JWT validation
- PyYAML -- frontmatter parsing
- sentry-sdk -- observability
- python-multipart -- form/file uploads

### Worker (Python 3.11)

- websockets -- orchestrator connection
- sentry-sdk -- observability
- System dependency: `git` (installed in Dockerfile)
- Bundled binary: `search` (compiled from `search/` in build stage)

### Search (Go 1.23)

- modernc.org/sqlite -- pure-Go SQLite driver (no CGO)
- gopkg.in/yaml.v3 -- YAML frontmatter parsing
- Dependencies vendored in `search/vendor/`

### CLI (Go 1.23)

- github.com/spf13/cobra -- CLI framework
- Dependencies vendored in `cli/vendor/`

### Dashboard (Python)

- fastapi, uvicorn, jinja2 -- web framework with templates
- httpx -- async HTTP client for orchestrator API
- python-multipart -- form handling

## Local Development

### Dashboard

```bash
cd applications/workspace/dashboard

# Set orchestrator URL and admin token
export WS_SERVER=https://ws-orchestrator.<your-domain>
export WS_TOKEN=<admin-token>

pip install -r requirements.txt
python -m dashboard
# Opens at http://127.0.0.1:8080
```

### CLI

```bash
cd applications/workspace/cli
go build -mod=vendor -o ws .

# Login
./ws login --server https://ws-orchestrator.<your-domain> --token <token>

# Use
./ws tasks
./ws start --task <task-id>
./ws ls -la
./ws done
```

### Search (standalone)

```bash
cd applications/workspace/search
go build -mod=vendor -o search .

export SEARCH_DB=/tmp/test.db
export WORKSPACE_DIR=/path/to/workspace
export AZURE_OPENAI_API_KEY=<key>  # for local dev without managed identity

./search index
./search query "some search term"
./search validate
./search new skill my-skill
```

## Task Configuration (`task.toml`)

Each task has a `task.toml` committed to the root of its git repository:

```toml
description = "A brief description of the task"
guide = """
Multi-line guide text shown to the agent
when a session starts.
"""
keywords = ["keyword1", "keyword2"]
index = true

[permissions]
writable = ["memories", "skills"]
hidden = ["task.toml"]
```

- `writable` -- directories the agent can write to (everything else is read-only)
- `hidden` -- files moved into `.ws/` during session setup (invisible to the agent but available to internal tools)
- `index` -- whether to build a search index for this task

## Authentication Model

The orchestrator supports three authentication methods, checked in order:

1. **Entra ID JWT** -- validated against the configured tenant and client ID. Grants full access.
2. **Pre-minted bearer tokens** -- created via the `/tokens` API. Can be scoped to specific tasks, have activation windows (time before first use), and usage lifetimes (time after first use). Can optionally carry an admin flag for write operations.
3. **Admin token** -- a static token set via `WS_ADMIN_TOKEN`. Grants full access.

Token format: `<scope>--<random>` (e.g., `my-task--a8f3b2c1...` or `all--a8f3b2c1...`).
