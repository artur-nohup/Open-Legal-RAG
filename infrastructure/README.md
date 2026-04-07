# Infrastructure

Terraform-managed Azure infrastructure for the RUP AI Search platform. All resources are in **germanywestcentral** under subscription `REDACTED`.

## Architecture Overview

```
                                ┌─────────────────────────────────────────────────────┐
                                │              Azure (germanywestcentral)              │
                                │                                                     │
                                │  ┌───────────────────────────────────────────────┐  │
                                │  │  VNet 10.0.0.0/16                             │  │
                                │  │                                               │  │
                                │  │  ┌─────────────────────────────────────────┐  │  │
                                │  │  │  container-apps  10.0.2.0/23            │  │  │
 GitHub Actions (OIDC) ────────►│  │  │  Container Apps Environment             │  │  │
       │                        │  │  │    ├── agentic-chunker                  │  │  │
       ├─► terraform plan/apply │  │  │    ├── search-interface                 │  │  │
       └─► build-deploy-app     │  │  │    ├── search-mcp                      │  │  │
                                │  │  │    ├── index-manager                    │  │  │
                                │  │  │    ├── extraction-worker + Tika sidecar │  │  │
                                │  │  │    ├── chunking-worker                  │  │  │
                                │  │  │    ├── field-extraction-worker           │  │  │
                                │  │  │    ├── embedding-worker                 │  │  │
                                │  │  │    ├── anonymisation-worker-v2          │  │  │
                                │  │  │    ├── indexing-worker                  │  │  │
                                │  │  │    └── ws-orchestrator                  │  │  │
                                │  │  └─────────────────────────────────────────┘  │  │
                                │  │                                               │  │
                                │  │  ┌─────────────────────────────────────────┐  │  │
                                │  │  │  private-endpoints  10.0.1.0/24         │  │  │
                                │  │  │    ├── pe-REDACTED-blob (10.0.1.4)   │  │  │
                                │  │  │    └── VPN gateway VM     (10.0.1.5)    │  │  │
                                │  │  └─────────────────────────────────────────┘  │  │
                                │  │                                               │  │
                                │  │  ┌─────────────────────────────────────────┐  │  │
                                │  │  │  functions  10.0.4.0/24                 │  │  │
                                │  │  │    └── pipeline-bridge (FC1 Flex)       │  │  │
                                │  │  └─────────────────────────────────────────┘  │  │
                                │  └───────────────────────────────────────────────┘  │
                                │                                                     │
                                │  Azure SQL (Serverless GP_S_Gen5_4)                 │
                                │  Key Vault (REDACTED)                │
                                │  Container Registry (REDACTED)              │
                                │  AI Services (gpt-5-nano, gpt-5-mini, embeddings)   │
                                │  Pipeline Storage (REDACTED — queues+files)  │
                                │  Client Storage (REDACTED — external data)       │
                                │  Application Insights                               │
                                └─────────────────────────────────────────────────────┘
                                         │                          │
                                    WireGuard                 Elastic Cloud
                                    REDACTED               (ES Serverless)
                                         │
                                  Corporate Network
                                  REDACTED (REDACTED)
                                    ├── REDACTED (MSSQL)
                                    └── REDACTED (SMB)
```

## Directory Structure

```
infrastructure/
├── bootstrap/                          # One-time setup scripts
│   ├── 01-bootstrap-azure.sh           #   Terraform state storage
│   └── 02-bootstrap-github.sh          #   GitHub OIDC federation
│
├── environments/
│   ├── dev/                            # Active environment
│   │   ├── main.tf                     #   All module calls + RBAC
│   │   ├── variables.tf                #   Feature flags + settings
│   │   ├── terraform.tfvars            #   Current values
│   │   ├── providers.tf                #   AzureRM, AzAPI, AzureAD, EC
│   │   ├── backend.tf                  #   Remote state in Azure Blob
│   │   ├── client-storage.tf           #   Imported REDACTED + PE
│   │   ├── container-app-auth.tf       #   Entra ID Easy Auth
│   │   └── outputs.tf                  #   FQDNs, IDs, endpoints
│   │
│   ├── swedencentral-gpu/              # GPU workload profiles (minimal)
│   └── .future/                        # Staging + prod (dormant)
│
└── modules/
    ├── networking/                     # VNet, subnets, NSGs, private DNS
    ├── container-apps/                 # CA Environment + apps
    ├── container-registry/             # ACR (Basic SKU)
    ├── key-vault/                      # RBAC-based secrets
    ├── mssql/                          # Azure SQL Serverless + migrations
    │   └── migrations/                 #   001–038 SQL migration scripts
    ├── ai-search/                      # Azure AI Search
    ├── ai-foundry/
    │   ├── hub/                        #   AI Foundry Hub + Project
    │   └── ai-services/               #   OpenAI model deployments
    ├── elasticsearch/                  # Elastic Cloud ES Serverless
    ├── function-app/
    │   └── pipeline-bridge/           #   FC1 Flex Consumption
    ├── storage-account/
    │   ├── pipeline/                  #   Queues + file shares
    │   ├── client-storage/            #   Imported external data store
    │   └── file-storage/              #   Premium (workspace system)
    ├── vpn-gateway/                   # WireGuard VM to corporate net
    ├── workspace/                     # Workspace orchestrator + jobs
    └── entra-auth/                    # Container App Entra ID auth
```

## Providers

| Provider | Version | Purpose |
|---|---|---|
| `azurerm` | ~> 4.0 | Core Azure resources |
| `azapi` | ~> 2.0 | Data-plane operations (AI Search indexes) |
| `azuread` | ~> 3.0 | Entra ID app registrations |
| `ec` | ~> 0.12 | Elastic Cloud ES Serverless |
| `random` | ~> 3.6 | Random password generation |

Authentication: OIDC from GitHub Actions. Local: `az login`.

## Feature Flags

Most subsystems are gated behind `enable_*` variables. Current state in `dev/terraform.tfvars`:

| Flag | Default | Dev | Controls |
|---|---|---|---|
| `enable_ai_search` | `true` | `false` | Azure AI Search service |
| `enable_extraction_pipeline` | `true` | `true` | All 6 pipeline workers + queues |
| `enable_mssql` | `true` | `true` | Azure SQL Serverless |
| `enable_function_app` | `false` | `true` | Pipeline bridge Function App |
| `enable_ai_foundry` | `false` | `true` | AI Hub + Services + model deployments |
| `enable_workspace` | `false` | `true` | Workspace orchestrator + jobs |
| `enable_vpn_gateway` | `false` | `true` | WireGuard VPN gateway VM |
| `enable_search_interface` | `false` | `true` | Search UI + MCP server |
| `enable_index_manager` | `false` | `true` | Index management UI |
| `enable_container_app_auth` | `false` | `true` | Entra ID Easy Auth on CAs |
| `enable_sentry` | `false` | `true` | Sentry error tracking |
| `elastic_cloud_api_key` | `""` | (set) | ES Serverless + indexing worker |

## Modules

### networking
VNet with three subnets (`private-endpoints`, `container-apps`, `functions`), NSGs, and private DNS zones for blob storage. The `container-apps` and `functions` subnets are delegated to `Microsoft.App/environments`.

### container-apps
Container Apps Environment with optional Log Analytics. Takes a map of app definitions — each with image, CPU/memory, env vars, secrets, Key Vault references, volumes, scaling rules, and optional sidecars. All apps use system-assigned managed identity.

### container-registry
Basic-tier ACR. Images are built on GitHub Actions runners (`docker build` + `docker push`) because ACR Tasks are blocked at subscription level.

### key-vault
RBAC-based Key Vault (no access policies). Declares secret names to generate URI references; actual values are seeded via `az keyvault secret set`. CI/CD and local dev identities get `Key Vault Secrets Officer`; service identities get `Key Vault Secrets User` (assigned in `main.tf`).

### mssql
Azure SQL Serverless (GP_S_Gen5_4, scales to 0.5 vCPU when idle). Contains 38 migration scripts in `migrations/` covering the document pipeline schema: `document_metadata_all` (base table), `document_metadata` (active-only view), `pipeline_steps`, `pipeline_queue`, `document_step_state`, and more.

### ai-search
Azure AI Search with configurable SKU, replicas, partitions, and optional private endpoint.

### ai-foundry
Two sub-modules: `hub` creates the AI Foundry Hub + Project + supporting storage/KV; `ai-services` creates the Cognitive Services account with configurable OpenAI model deployments (currently gpt-5-nano, gpt-5-mini, text-embedding-3-small).

### elasticsearch
Creates an Elastic Cloud ES Serverless project and writes credentials (`elasticsearch-url`, `elasticsearch-username`, `elasticsearch-password`) directly into Key Vault.

### function-app/pipeline-bridge
FC1 Flex Consumption Function App. Acts as the bridge between SQL triggers and the pipeline queue system. VNet-integrated via the `functions` subnet.

### storage-account
Three sub-modules for different storage needs:
- **pipeline/** — Queues (`extraction-tasks`, `chunking-tasks`, `embedding-tasks`, etc.) + file shares
- **client-storage/** — Wraps the imported `REDACTED` account with lifecycle protections
- **file-storage/** — Premium FileStorage for the workspace system

### vpn-gateway
Ubuntu 24.04 VM with WireGuard site-to-site tunnel to corporate network. Static public IP, private key persisted in Key Vault. Includes sync-daemon for corporate data sync. See `modules/vpn-gateway/README.md` for operational docs.

### workspace
Container App (orchestrator) + Container App Jobs (workers) for the workspace system. Includes Entra ID auth, Premium file storage, and a releases blob storage for CLI binaries.

### entra-auth
Entra ID application registration + service principal for Container App Easy Auth. Configurable per-app excluded paths and unauthenticated action.

## Secrets Management

All secrets live in Key Vault (`REDACTED`). Three patterns:

**Container Apps** — three places in `main.tf`:
1. `module "key_vault" { secret_names = [...] }` — register the name
2. `keyvault_secrets = { name = module.key_vault.secret_uris["name"] }` — reference the URI
3. `secret_env = { ENV_VAR = "name" }` — map to env var

**Function Apps** — `@Microsoft.KeyVault(SecretUri=...)` in app settings.

**Seeding** — always via CLI: `az keyvault secret set --vault-name REDACTED --name <name> --value <value>`

Never put secret values in `.tf` files, `.tfvars`, or git.

## RBAC Pattern

Every service identity gets role assignments defined in `main.tf` (not inside modules, to avoid circular dependencies):

| Role | Scope | Assigned to |
|---|---|---|
| Key Vault Secrets User | Key Vault | All Container Apps, Function App, VPN VM |
| AcrPull | Container Registry | All Container Apps |
| Storage Queue Data Contributor | Pipeline Storage | Pipeline workers, Function App |
| Storage Blob Data Reader | Client Storage | Extraction worker, Index manager |
| Storage Blob Data Contributor | Client Storage | VPN VM (sync-daemon) |
| Cognitive Services OpenAI User | AI Services | Field extraction, Embedding, Anonymisation workers |
| Key Vault Secrets Officer | Key Vault | CI/CD identity, local dev |

## CI/CD Workflows

Terraform and app deploys are separate:

| Workflow | Trigger | Action |
|---|---|---|
| `terraform-plan.yml` | PR to main | Plan + comment on PR |
| `terraform-apply.yml` | Push to main | Apply |
| `terraform-drift.yml` | Scheduled | Detect drift |
| `build-deploy-app.yml` | Reusable | Build + push image + update CA |
| `deploy-*.yml` (per app) | Path filter + dispatch | Calls build-deploy-app |

**Deployment order matters**: Terraform creates Container Apps with placeholder images. Deploy workflows push real images. Never run them simultaneously — Terraform overwrites deployed images.

## Quick Start

```bash
# First time: bootstrap state storage + OIDC
cd infrastructure/bootstrap
./01-bootstrap-azure.sh
./02-bootstrap-github.sh

# Deploy
cd infrastructure/environments/dev
terraform init
terraform plan -var="mssql_admin_password=$SQL_PASS"
terraform apply -var="mssql_admin_password=$SQL_PASS"

# Seed a new secret
az keyvault secret set --vault-name REDACTED \
  --name my-secret --value "the-value"
```

## Known Gotchas

- **Container App Environment recreation**: Azure auto-populates `infrastructure_resource_group_name` on VNet-integrated environments. The module uses `ignore_changes` to prevent ForceNew destroy+recreate (~20 min downtime).
- **ACR Tasks blocked**: Use `docker build` + `docker push` from runners instead of `az acr build`.
- **FC1 networking**: Flex Consumption uses `Microsoft.App/environments` delegation (not `Microsoft.Web/serverFarms`). Service endpoints don't work — use private endpoints.
- **`for_each` + sensitive**: Environment storages must not be sensitive (Terraform limitation).
- **Terraform + deploy race**: Always re-trigger deploy workflows after Terraform completes.
- **NSG SSH rules drift**: Terraform sets hardcoded IPs; update via CLI after IP changes.
