#===============================================================================
# Main Terraform Configuration
# Development Environment
#===============================================================================

locals {
  environment = var.environment
  project     = var.project_name

  # Standard naming convention: {resource-type}-{project}-{environment}
  name_prefix = "${var.project_name}-${var.environment}"

  tags = {
    Environment = local.environment
    Project     = local.project
    ManagedBy   = "Terraform"
    Repository  = "REDACTED_repo"
  }

  # Elasticsearch — shorthand for the triple guard (feature flag + API key + pipeline)
  elasticsearch_ready = var.enable_elasticsearch && var.elastic_cloud_api_key != ""

  # Elasticsearch KV secrets — conditionally included only when the module exists
  elasticsearch_secret_env = local.elasticsearch_ready ? {
    ELASTICSEARCH_URL      = "elasticsearch-url"
    ELASTICSEARCH_USERNAME = "elasticsearch-username"
    ELASTICSEARCH_PASSWORD = "elasticsearch-password"
  } : {}
  elasticsearch_keyvault_secrets = local.elasticsearch_ready ? {
    elasticsearch-url      = module.elasticsearch[0].secret_uris["elasticsearch-url"]
    elasticsearch-username = module.elasticsearch[0].secret_uris["elasticsearch-username"]
    elasticsearch-password = module.elasticsearch[0].secret_uris["elasticsearch-password"]
  } : {}

  # Pipeline storage — always created; queues only used when pipeline is enabled
  pipeline_queue_connection = module.pipeline_storage.primary_connection_string
  pipeline_account_name     = module.pipeline_storage.name
  pipeline_storage_id       = module.pipeline_storage.id
  extraction_worker_principal_id = try(
    module.container_apps.container_apps["extraction-worker"].identity.principal_id,
    ""
  )
  chunking_worker_principal_id = try(
    module.container_apps.container_apps["chunking-worker"].identity.principal_id,
    ""
  )
  field_extraction_worker_principal_id = try(
    module.container_apps.container_apps["field-extraction-worker"].identity.principal_id,
    ""
  )
  embedding_worker_principal_id = try(
    module.container_apps.container_apps["embedding-worker"].identity.principal_id,
    ""
  )
  anonymisation_worker_v2_principal_id = try(
    module.container_apps.container_apps["anonymisation-worker-v2"].identity.principal_id,
    ""
  )
  indexing_worker_principal_id = try(
    module.container_apps.container_apps["indexing-worker"].identity.principal_id,
    ""
  )
  search_interface_principal_id = try(
    module.container_apps.container_apps["search-interface"].identity.principal_id,
    ""
  )
  search_mcp_principal_id = try(
    module.container_apps.container_apps["search-mcp"].identity.principal_id,
    ""
  )
  index_manager_principal_id = try(
    module.container_apps.container_apps["index-manager"].identity.principal_id,
    ""
  )

  # Sentry DSN — empty string when disabled, which makes all SDKs no-op
  effective_sentry_dsn = var.enable_sentry ? var.sentry_dsn : ""
}

# Current identity (OIDC service principal) — used for Key Vault officer role
data "azurerm_client_config" "current" {}

#-------------------------------------------------------------------------------
# Resource Group
#-------------------------------------------------------------------------------
resource "azurerm_resource_group" "main" {
  name     = "rg-${local.name_prefix}"
  location = var.location
  tags     = local.tags
}

#-------------------------------------------------------------------------------
# Networking
#-------------------------------------------------------------------------------
module "networking" {
  source = "../../modules/networking"

  name                = "vnet-${local.name_prefix}"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location
  address_space       = var.vnet_address_space

  subnets = {
    private-endpoints = {
      address_prefixes = ["10.0.1.0/24"]
    }
    container-apps = {
      address_prefixes = ["10.0.2.0/23"]
      delegation = {
        name                       = "container-apps-delegation"
        service_delegation_name    = "Microsoft.App/environments"
        service_delegation_actions = ["Microsoft.Network/virtualNetworks/subnets/join/action"]
      }
    }
    functions = {
      address_prefixes = ["10.0.4.0/24"]
      delegation = {
        name                       = "functions-delegation"
        service_delegation_name    = "Microsoft.App/environments"
        service_delegation_actions = ["Microsoft.Network/virtualNetworks/subnets/join/action"]
      }
    }
  }

  private_dns_zones = merge(
    var.enable_private_endpoints ? {
      search = "privatelink.search.windows.net"
    } : {},
    {
      blob = "privatelink.blob.core.windows.net"
    }
  )

  tags = local.tags
}

#-------------------------------------------------------------------------------
# Subnet NSG rules for VPN gateway VM (private-endpoints subnet)
# The VM NIC has its own NSG, but Azure evaluates subnet NSG first —
# both must allow the traffic. These rules let WireGuard + SSH reach the VM.
#-------------------------------------------------------------------------------
resource "azurerm_network_security_rule" "pe_allow_ssh_vpn" {
  count                       = var.enable_vpn_gateway && var.vpn_ssh_public_key != "" ? 1 : 0
  name                        = "AllowSSH-VPN"
  priority                    = 100
  direction                   = "Inbound"
  access                      = "Allow"
  protocol                    = "Tcp"
  source_port_range           = "*"
  destination_port_range      = "22"
  source_address_prefixes     = ["REDACTED-IP/32", "REDACTED-IP/32", "REDACTED-IP-RANGE/24"]
  destination_address_prefix  = "*"
  resource_group_name         = azurerm_resource_group.main.name
  network_security_group_name = "nsg-private-endpoints"

  depends_on = [module.networking]
}

resource "azurerm_network_security_rule" "pe_allow_wireguard_vpn" {
  count                       = var.enable_vpn_gateway && var.vpn_ssh_public_key != "" ? 1 : 0
  name                        = "AllowWireGuard-VPN"
  priority                    = 110
  direction                   = "Inbound"
  access                      = "Allow"
  protocol                    = "Udp"
  source_port_range           = "*"
  destination_port_range      = "51820"
  source_address_prefix       = "*"
  destination_address_prefix  = "*"
  resource_group_name         = azurerm_resource_group.main.name
  network_security_group_name = "nsg-private-endpoints"

  depends_on = [module.networking]
}

#-------------------------------------------------------------------------------
# Pipeline Storage (queues + file shares for the whole application)
#-------------------------------------------------------------------------------
module "pipeline_storage" {
  source = "../../modules/storage-account/pipeline"

  name                      = "stREDACTEDpipelinedev"
  resource_group_name       = azurerm_resource_group.main.name
  location                  = azurerm_resource_group.main.location
  shared_access_key_enabled = true # Required for Container App file share mounts

  queue_names = ["extraction-tasks", "chunking-tasks", "embedding-tasks", "field-extraction-tasks", "anonymisation-tasks", "indexing-tasks"]

  file_shares = {
    chunker-data = {
      quota       = 5
      access_tier = "TransactionOptimized"
    }
  }

  tags = local.tags
}

#-------------------------------------------------------------------------------
# Azure AI Search
#-------------------------------------------------------------------------------
module "ai_search" {
  count  = var.enable_ai_search ? 1 : 0
  source = "../../modules/ai-search"

  name                = "srch-${local.name_prefix}"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location

  sku             = var.search_sku
  replica_count   = var.search_replica_count
  partition_count = var.search_partition_count

  # In dev, allow public access and API keys for easier testing
  public_network_access_enabled = !var.enable_private_endpoints
  local_authentication_enabled  = true # Allow API keys in dev
  allowed_ips                   = var.enable_private_endpoints ? var.allowed_ip_ranges : []

  # Private endpoint
  enable_private_endpoint    = var.enable_private_endpoints
  private_endpoint_subnet_id = var.enable_private_endpoints ? module.networking.subnet_ids["private-endpoints"] : null
  private_dns_zone_id        = var.enable_private_endpoints ? module.networking.private_dns_zone_ids["search"] : null

  tags = local.tags
}

#-------------------------------------------------------------------------------
# Elastic Cloud — Azure Marketplace Serverless monitor
# Routes Elastic Cloud usage through the Azure subscription.
# Must live in northeurope (Serverless monitors only support East US, West US 2,
# North Europe, Australia East — not germanywestcentral or westeurope).
# Uses azapi_resource because azurerm_elastic_cloud_elasticsearch does not
# expose the hostingType parameter needed for Serverless.
#-------------------------------------------------------------------------------
resource "azapi_resource" "elastic_billing" {
  count = var.enable_elasticsearch ? 1 : 0

  type      = "Microsoft.Elastic/monitors@2025-01-15-preview"
  name      = "elastic-REDACTED-dev"
  parent_id = azurerm_resource_group.main.id
  location  = "northeurope"

  schema_validation_enabled = false

  body = {
    sku = {
      name = "ess-consumption-2024_Monthly"
    }
    properties = {
      hostingType    = "Serverless"
      generateApiKey = true
      userInfo = {
        emailAddress = "REDACTED@REDACTED.example"
        firstName    = "REDACTED"
        lastName     = "REDACTED"
      }
      projectDetails = {
        configurationType = "GeneralPurpose"
        projectType       = "Elasticsearch"
      }
    }
  }

  tags = local.tags
}

#-------------------------------------------------------------------------------
# Elastic Cloud — Elasticsearch Serverless
# The actual search project in azure-germanywestcentral, managed by the ec
# provider. Billing flows through the Azure Marketplace monitor above.
#-------------------------------------------------------------------------------
module "elasticsearch" {
  count  = local.elasticsearch_ready ? 1 : 0
  source = "../../modules/elasticsearch"

  name         = local.name_prefix
  region_id    = "azure-germanywestcentral"
  search_power = 28
  boost_window = 7
  key_vault_id = module.key_vault.id
}

#-------------------------------------------------------------------------------
# Container Registry
#-------------------------------------------------------------------------------
module "container_registry" {
  source = "../../modules/container-registry"

  name                = "cr${replace(local.name_prefix, "-", "")}"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location
  sku                 = "Basic"
  admin_enabled       = true

  tags = local.tags
}

#-------------------------------------------------------------------------------
# Key Vault (application secrets)
# Secret values are seeded via CLI, not Terraform — see README.
# Service identity RBAC is defined below (after Container Apps / Function App)
# to avoid circular dependencies.
#-------------------------------------------------------------------------------
module "key_vault" {
  source = "../../modules/key-vault"

  name                = "kvapp-${local.name_prefix}"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location

  # CI/CD identity + local dev get read/write access for seeding secrets
  secrets_officers = {
    cicd  = data.azurerm_client_config.current.object_id
    admin = "REDACTED-OBJECT-ID"
  }

  # Declare secret names to generate URIs (values come from CLI, not Terraform)
  # Note: elasticsearch-url, elasticsearch-username, elasticsearch-password are managed by module.elasticsearch
  secret_names = [
    "azure-openai-api-key",
    "openai-api-key",
    "sql-connection-string",
    "ws-admin-token",
    "ovpn-config",
    "ovpn-username",
    "ovpn-password",
    "sql-corp-host",
    "sql-corp-port",
    "sql-corp-user",
    "sql-corp-password",
    "smb-corp-user",
    "smb-corp-password",
    "wg-private-key",
    "qwen-api-key",
    "process-api-key",
    "mcp-auth-token",
    "pipeline-kill-switch-key",
    "entra-client-secret",
  ]

  tags = local.tags
}

#-------------------------------------------------------------------------------
# Container Apps
#-------------------------------------------------------------------------------
module "container_apps" {
  source = "../../modules/container-apps"

  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location
  environment_name    = "cae-${local.name_prefix}"

  create_log_analytics = true
  log_analytics_name   = "log-${local.name_prefix}"
  logs_destination     = var.container_apps_logs_destination

  infrastructure_subnet_id = module.networking.subnet_ids["container-apps"]

  environment_storages = {
    chunker-data = {
      account_name = module.pipeline_storage.name
      share_name   = "chunker-data"
      access_key   = module.pipeline_storage.primary_access_key
      access_mode  = "ReadWrite"
    }
  }

  container_apps = merge({
    agentic-chunker = {
      image        = "mcr.microsoft.com/azuredocs/containerapps-helloworld:latest"
      cpu          = 1.0
      memory       = "2Gi"
      min_replicas = var.container_apps_min_replicas
      max_replicas = var.container_apps_max_replicas

      ingress = {
        external_enabled = true
        target_port      = 8000
        # IP restrictions are managed via Azure CLI, not Terraform.
        # See ignore_changes in the module for details.
      }

      env = {
        DATA_DIR              = "/data"
        ENABLE_WEB_UI         = "true"
        CORS_ORIGINS          = "*"
        CHUNKING_MODE         = var.chunking_mode
        QUEUE_WORKERS         = tostring(var.queue_workers)
        QUEUE_MAX_SIZE        = tostring(var.queue_max_size)
        QUEUE_ITEM_TTL        = tostring(var.queue_item_ttl)
        AZURE_OPENAI_ENDPOINT = "https://REDACTED.openai.azure.com"
        MAX_OUTPUT_TOKENS     = "100000"
        SENTRY_DSN            = local.effective_sentry_dsn
        SENTRY_ENVIRONMENT    = local.environment
      }

      secret_env = {
        AZURE_OPENAI_API_KEY = "azure-openai-api-key"
        OPENAI_API_KEY       = "openai-api-key"
        PROCESS_API_KEY      = "process-api-key"
      }

      # Key Vault secret references (value fetched at runtime via managed identity)
      keyvault_secrets = {
        azure-openai-api-key = module.key_vault.secret_uris["azure-openai-api-key"]
        openai-api-key       = module.key_vault.secret_uris["openai-api-key"]
        process-api-key      = module.key_vault.secret_uris["process-api-key"]
      }

      # Direct secrets only for auto-generated values that can't come from KV
      secrets = var.enable_container_app_auth && contains(keys(var.auth_app_configs), "agentic-chunker") ? {
        microsoft-provider-authentication-secret = module.entra_auth[0].client_secret_value
      } : {}

      volumes = [{
        name         = "chunker-data-volume"
        storage_name = "chunker-data"
        storage_type = "AzureFile"
      }]

      volume_mounts = [{
        name = "chunker-data-volume"
        path = "/data"
      }]

      # Registry config added by deploy workflow after first image push.
      # Adding it here before an ACR image exists causes the revision to hang.
    }
    },
    var.enable_search_interface ? {
      search-interface = {
        image        = "mcr.microsoft.com/azuredocs/containerapps-helloworld:latest"
        cpu          = 0.5
        memory       = "1Gi"
        min_replicas = 0
        max_replicas = var.search_interface_max_replicas

        ingress = {
          external_enabled = true
          target_port      = 3000
        }

        http_scale_rule = {
          name                = "http-requests"
          concurrent_requests = 1
        }

        env = {
          AZURE_OPENAI_ENDPOINT = "https://REDACTED.openai.azure.com"
          EMBEDDING_MODEL       = "text-embedding-3-small"
          ES_INDEX_NAME         = "nda_documents_hq_d1536"
          SENTRY_DSN            = local.effective_sentry_dsn
          SENTRY_ENVIRONMENT    = local.environment
        }

        secret_env = merge({
          AZURE_OPENAI_API_KEY = "azure-openai-api-key"
          OPENAI_API_KEY       = "azure-openai-api-key"
        }, local.elasticsearch_secret_env)

        keyvault_secrets = merge({
          azure-openai-api-key = module.key_vault.secret_uris["azure-openai-api-key"]
        }, local.elasticsearch_keyvault_secrets)

        secrets = var.enable_container_app_auth && contains(keys(var.auth_app_configs), "search-interface") ? {
          microsoft-provider-authentication-secret = module.entra_auth[0].client_secret_value
        } : {}

        # Registry config added by deploy workflow after first image push.
        # Adding it here before an ACR image exists causes the revision to hang.
      }
    } : {},
    var.enable_search_interface ? {
      search-mcp = {
        image        = "mcr.microsoft.com/azuredocs/containerapps-helloworld:latest"
        cpu          = 0.25
        memory       = "0.5Gi"
        min_replicas = 1
        max_replicas = 1

        ingress = {
          external_enabled = true
          target_port      = 8000
        }

        http_scale_rule = {
          name                = "http-requests"
          concurrent_requests = 5
        }

        env = {
          MCP_HTTP_PORT         = "8000"
          AZURE_OPENAI_ENDPOINT = "https://REDACTED.openai.azure.com"
          EMBEDDING_MODEL       = "text-embedding-3-small"
          ES_INDEX_NAME         = "nda_documents_hq_d1536"
          ENTRA_TENANT_ID       = var.enable_container_app_auth ? module.entra_auth[0].tenant_id : ""
          ENTRA_CLIENT_ID       = var.enable_container_app_auth ? module.entra_auth[0].client_id : ""
        }

        secret_env = merge({
          AZURE_OPENAI_API_KEY     = "azure-openai-api-key"
          OPENAI_API_KEY           = "azure-openai-api-key"
          MCP_AUTH_TOKEN           = "mcp-auth-token"
          PIPELINE_KILL_SWITCH_KEY = "pipeline-kill-switch-key"
          ENTRA_CLIENT_SECRET      = "entra-client-secret"
        }, local.elasticsearch_secret_env)

        keyvault_secrets = merge({
          azure-openai-api-key     = module.key_vault.secret_uris["azure-openai-api-key"]
          mcp-auth-token           = module.key_vault.secret_uris["mcp-auth-token"]
          pipeline-kill-switch-key = module.key_vault.secret_uris["pipeline-kill-switch-key"]
          entra-client-secret      = module.key_vault.secret_uris["entra-client-secret"]
        }, local.elasticsearch_keyvault_secrets)

        secrets = {}

        # Registry config added by deploy workflow after first image push.
        # Adding it here before an ACR image exists causes the revision to hang.
      }
    } : {},
    var.enable_index_manager ? {
      index-manager = {
        image        = "mcr.microsoft.com/azuredocs/containerapps-helloworld:latest"
        cpu          = 0.5
        memory       = "1Gi"
        min_replicas = 0
        max_replicas = var.index_manager_max_replicas

        ingress = {
          external_enabled = true
          target_port      = 3000
        }

        http_scale_rule = {
          name                = "http-requests"
          concurrent_requests = 1
        }

        env = {
          BLOB_STORAGE_ACCOUNT_URL            = trimsuffix(module.client_storage.primary_blob_endpoint, "/")
          PIPELINE_QUEUE_STORAGE_ACCOUNT_NAME = module.pipeline_storage.name
          BRIDGE_SIGNAL_STORAGE_ACCOUNT_NAME  = var.enable_function_app ? module.pipeline_bridge[0].storage_account_name : ""
          BRIDGE_SIGNAL_QUEUE_NAME            = "bridge-signal"
          PIPELINE_WORKER_RESOURCE_IDS_JSON = jsonencode(compact([
            var.enable_extraction_pipeline ? "/subscriptions/${data.azurerm_client_config.current.subscription_id}/resourceGroups/${azurerm_resource_group.main.name}/providers/Microsoft.App/containerApps/extraction-worker" : null,
            var.enable_extraction_pipeline ? "/subscriptions/${data.azurerm_client_config.current.subscription_id}/resourceGroups/${azurerm_resource_group.main.name}/providers/Microsoft.App/containerApps/chunking-worker" : null,
            var.enable_extraction_pipeline ? "/subscriptions/${data.azurerm_client_config.current.subscription_id}/resourceGroups/${azurerm_resource_group.main.name}/providers/Microsoft.App/containerApps/field-extraction-worker" : null,
            var.enable_extraction_pipeline ? "/subscriptions/${data.azurerm_client_config.current.subscription_id}/resourceGroups/${azurerm_resource_group.main.name}/providers/Microsoft.App/containerApps/embedding-worker" : null,
            var.enable_extraction_pipeline ? "/subscriptions/${data.azurerm_client_config.current.subscription_id}/resourceGroups/${azurerm_resource_group.main.name}/providers/Microsoft.App/containerApps/anonymisation-worker-v2" : null,
            (var.enable_extraction_pipeline && local.elasticsearch_ready) ? "/subscriptions/${data.azurerm_client_config.current.subscription_id}/resourceGroups/${azurerm_resource_group.main.name}/providers/Microsoft.App/containerApps/indexing-worker" : null,
          ]))
          SENTRY_DSN         = local.effective_sentry_dsn
          SENTRY_ENVIRONMENT = local.environment
        }

        secret_env = {
          SQL_CONNECTION_STRING    = "sql-connection-string"
          PIPELINE_KILL_SWITCH_KEY = "pipeline-kill-switch-key"
        }

        keyvault_secrets = {
          sql-connection-string    = module.key_vault.secret_uris["sql-connection-string"]
          pipeline-kill-switch-key = module.key_vault.secret_uris["pipeline-kill-switch-key"]
        }

        secrets = var.enable_container_app_auth && contains(keys(var.auth_app_configs), "index-manager") ? {
          microsoft-provider-authentication-secret = module.entra_auth[0].client_secret_value
        } : {}

        # Registry config added by deploy workflow after first image push.
        # Adding it here before an ACR image exists causes the revision to hang.
      }
    } : {},
    var.enable_extraction_pipeline ? {
      extraction-worker = {
        image        = "mcr.microsoft.com/azuredocs/containerapps-helloworld:latest"
        cpu          = 1.0
        memory       = "2Gi"
        min_replicas = 0
        max_replicas = var.extraction_max_replicas

        startup_probe = {
          port                    = 8081
          failure_count_threshold = 30 # 150s budget for Tika sidecar startup
        }

        sidecars = [{
          name   = "tika"
          image  = "docker.elastic.co/integrations/data-extraction-service:0.3.6"
          cpu    = 1.5
          memory = "3Gi"
          env = {
            JAVA_OPTS = "-Xms512m -Xmx2g -XX:+UseG1GC"
          }
        }]

        env = {
          QUEUE_STORAGE_ACCOUNT_NAME = local.pipeline_account_name
          QUEUE_NAME                 = "extraction-tasks"
          STEP_ID                    = "extraction"
          TIKA_ENDPOINT              = "http://localhost:8090"
          BLOB_STORAGE_ACCOUNT_NAME  = "REDACTED_storage"
          CONCURRENT_WORKERS         = "4"
          VISIBILITY_TIMEOUT         = "600"
          HEALTH_PORT                = "8081"
          SENTRY_DSN                 = local.effective_sentry_dsn
          SENTRY_ENVIRONMENT         = local.environment
          SENTRY_TRACES_SAMPLE_RATE  = "1.0"
        }

        secret_env = {
          SQL_CONNECTION_STRING = "sql-connection-string"
        }

        keyvault_secrets = {
          sql-connection-string = module.key_vault.secret_uris["sql-connection-string"]
        }

        secrets = {
          queue-connection-string = local.pipeline_queue_connection
        }

        custom_scale_rule = {
          name             = "queue-length"
          custom_rule_type = "azure-queue"
          metadata = {
            queueName   = "extraction-tasks"
            queueLength = "3"
          }
          authentication = [{
            secret_name       = "queue-connection-string"
            trigger_parameter = "connection"
          }]
        }
      }
    } : {},
    var.enable_extraction_pipeline ? {
      chunking-worker = {
        image        = "mcr.microsoft.com/azuredocs/containerapps-helloworld:latest"
        cpu          = 1.0
        memory       = "2Gi"
        min_replicas = 0
        max_replicas = var.chunking_max_replicas

        startup_probe = { port = 8081 }

        env = {
          QUEUE_STORAGE_ACCOUNT_NAME = local.pipeline_account_name
          QUEUE_NAME                 = "chunking-tasks"
          STEP_ID                    = "chunking"
          CONCURRENT_WORKERS         = "5"
          RATE_LIMIT_ENABLED         = "true"
          CHUNKING_MODE              = var.chunking_mode
          MODEL_NAME                 = "gpt-5-mini"
          AZURE_OPENAI_ENDPOINT      = "https://REDACTED.openai.azure.com"
          MAX_OUTPUT_TOKENS          = "60000"
          QWEN_API_BASE              = "https://api.runpod.ai/v2/REDACTED/openai/v1"
          QWEN_MODEL                 = "Qwen/Qwen3.5-35B-A3B-GPTQ-Int4"
          HEALTH_PORT                = "8081"
          SENTRY_DSN                 = local.effective_sentry_dsn
          SENTRY_ENVIRONMENT         = local.environment
          SENTRY_TRACES_SAMPLE_RATE  = "1.0"
          SENTRY_INCLUDE_PROMPTS     = "true"
        }

        secret_env = {
          SQL_CONNECTION_STRING = "sql-connection-string"
          AZURE_OPENAI_API_KEY  = "azure-openai-api-key"
          OPENAI_API_KEY        = "openai-api-key"
          QWEN_API_KEY          = "qwen-api-key"
        }

        keyvault_secrets = {
          sql-connection-string = module.key_vault.secret_uris["sql-connection-string"]
          azure-openai-api-key  = module.key_vault.secret_uris["azure-openai-api-key"]
          openai-api-key        = module.key_vault.secret_uris["openai-api-key"]
          qwen-api-key          = module.key_vault.secret_uris["qwen-api-key"]
        }

        secrets = {
          queue-connection-string = local.pipeline_queue_connection
        }

        custom_scale_rule = {
          name             = "queue-length"
          custom_rule_type = "azure-queue"
          metadata = {
            queueName   = "chunking-tasks"
            queueLength = "1"
          }
          authentication = [{
            secret_name       = "queue-connection-string"
            trigger_parameter = "connection"
          }]
        }
      }
    } : {},
    var.enable_extraction_pipeline ? {
      field-extraction-worker = {
        image        = "mcr.microsoft.com/azuredocs/containerapps-helloworld:latest"
        cpu          = 1.0
        memory       = "2Gi"
        min_replicas = 0
        max_replicas = var.field_extraction_max_replicas

        startup_probe = { port = 8081 }

        env = {
          QUEUE_STORAGE_ACCOUNT_NAME = local.pipeline_account_name
          QUEUE_NAME                 = "field-extraction-tasks"
          STEP_ID                    = "field_extraction"
          CONCURRENT_WORKERS         = "20"
          RATE_LIMIT_ENABLED         = "true"
          LLM_PROVIDER               = "azure"
          LLM_MODEL                  = "gpt-5-nano"
          LLM_BASE_URL               = var.enable_ai_foundry ? module.ai_services[0].endpoint : ""
          HEALTH_PORT                = "8081"
          SENTRY_DSN                 = local.effective_sentry_dsn
          SENTRY_ENVIRONMENT         = local.environment
          SENTRY_TRACES_SAMPLE_RATE  = "1.0"
        }

        secret_env = {
          SQL_CONNECTION_STRING = "sql-connection-string"
        }

        keyvault_secrets = {
          sql-connection-string = module.key_vault.secret_uris["sql-connection-string"]
        }

        secrets = {
          queue-connection-string = local.pipeline_queue_connection
        }

        custom_scale_rule = {
          name             = "queue-length"
          custom_rule_type = "azure-queue"
          metadata = {
            queueName   = "field-extraction-tasks"
            queueLength = "3"
          }
          authentication = [{
            secret_name       = "queue-connection-string"
            trigger_parameter = "connection"
          }]
        }
      }
    } : {},
    var.enable_extraction_pipeline ? {
      anonymisation-worker-v2 = {
        image        = "mcr.microsoft.com/azuredocs/containerapps-helloworld:latest"
        cpu          = 1.0
        memory       = "2Gi"
        min_replicas = 0
        max_replicas = 1

        startup_probe = { port = 8081 }

        env = {
          QUEUE_STORAGE_ACCOUNT_NAME = local.pipeline_account_name
          QUEUE_NAME                 = "anonymisation-tasks"
          STEP_ID                    = "anonymisation"
          CONCURRENT_WORKERS         = "30"
          RATE_LIMIT_ENABLED         = "true"
          LLM_MODEL                  = "gpt-5-nano"
          LLM_BASE_URL               = var.enable_ai_foundry ? module.ai_services[0].endpoint : ""
          FUZZY_THRESHOLD            = "85"
          MAX_CHUNK_CHARS            = "16000"
          OVERLAP_CHARS              = "500"
          HEALTH_PORT                = "8081"
          SENTRY_DSN                 = local.effective_sentry_dsn
          SENTRY_ENVIRONMENT         = local.environment
          SENTRY_TRACES_SAMPLE_RATE  = "1.0"
        }

        secret_env = {
          SQL_CONNECTION_STRING = "sql-connection-string"
          AZURE_OPENAI_API_KEY  = "azure-openai-api-key"
          OPENAI_API_KEY        = "openai-api-key"
        }

        keyvault_secrets = {
          sql-connection-string = module.key_vault.secret_uris["sql-connection-string"]
          azure-openai-api-key  = module.key_vault.secret_uris["azure-openai-api-key"]
          openai-api-key        = module.key_vault.secret_uris["openai-api-key"]
        }

        secrets = {
          queue-connection-string = local.pipeline_queue_connection
        }

        custom_scale_rule = {
          name             = "queue-length"
          custom_rule_type = "azure-queue"
          metadata = {
            queueName   = "anonymisation-tasks"
            queueLength = "3"
          }
          authentication = [{
            secret_name       = "queue-connection-string"
            trigger_parameter = "connection"
          }]
        }
      }
    } : {},
    var.enable_extraction_pipeline ? {
      embedding-worker = {
        image        = "mcr.microsoft.com/azuredocs/containerapps-helloworld:latest"
        cpu          = 1.0
        memory       = "2Gi"
        min_replicas = 0
        max_replicas = 1

        startup_probe = { port = 8081 }

        env = {
          QUEUE_STORAGE_ACCOUNT_NAME = local.pipeline_account_name
          QUEUE_NAME                 = "embedding-tasks"
          STEP_ID                    = "embedding"
          CONCURRENT_WORKERS         = "20"
          RATE_LIMIT_ENABLED         = "true"
          EMBEDDING_MODEL            = "text-embedding-3-small"
          EMBED_BATCH_SIZE           = "128"
          LLM_BASE_URL               = var.enable_ai_foundry ? module.ai_services[0].endpoint : ""
          HEALTH_PORT                = "8081"
          SENTRY_DSN                 = local.effective_sentry_dsn
          SENTRY_ENVIRONMENT         = local.environment
          SENTRY_TRACES_SAMPLE_RATE  = "1.0"
        }

        secret_env = {
          SQL_CONNECTION_STRING = "sql-connection-string"
        }

        keyvault_secrets = {
          sql-connection-string = module.key_vault.secret_uris["sql-connection-string"]
        }

        secrets = {
          queue-connection-string = local.pipeline_queue_connection
        }

        custom_scale_rule = {
          name             = "queue-length"
          custom_rule_type = "azure-queue"
          metadata = {
            queueName   = "embedding-tasks"
            queueLength = "3"
          }
          authentication = [{
            secret_name       = "queue-connection-string"
            trigger_parameter = "connection"
          }]
        }
      }
    } : {},
    var.enable_extraction_pipeline && local.elasticsearch_ready ? {
      indexing-worker = {
        image        = "mcr.microsoft.com/azuredocs/containerapps-helloworld:latest"
        cpu          = 1.0
        memory       = "2Gi"
        min_replicas = 0
        max_replicas = 1

        startup_probe = { port = 8081 }

        env = {
          QUEUE_STORAGE_ACCOUNT_NAME = local.pipeline_account_name
          QUEUE_NAME                 = "indexing-tasks"
          STEP_ID                    = "indexing"
          CONCURRENT_WORKERS         = "20"
          VISIBILITY_TIMEOUT         = "300"
          POLL_INTERVAL              = "0.5"
          HEALTH_PORT                = "8081"
          SENTRY_DSN                 = local.effective_sentry_dsn
          SENTRY_ENVIRONMENT         = local.environment
          SENTRY_TRACES_SAMPLE_RATE  = "1.0"
        }

        secret_env = {
          SQL_CONNECTION_STRING  = "sql-connection-string"
          ELASTICSEARCH_URL      = "elasticsearch-url"
          ELASTICSEARCH_USERNAME = "elasticsearch-username"
          ELASTICSEARCH_PASSWORD = "elasticsearch-password"
        }

        keyvault_secrets = {
          sql-connection-string  = module.key_vault.secret_uris["sql-connection-string"]
          elasticsearch-url      = module.elasticsearch[0].secret_uris["elasticsearch-url"]
          elasticsearch-username = module.elasticsearch[0].secret_uris["elasticsearch-username"]
          elasticsearch-password = module.elasticsearch[0].secret_uris["elasticsearch-password"]
        }

        secrets = {
          queue-connection-string = local.pipeline_queue_connection
        }

        custom_scale_rule = {
          name             = "queue-length"
          custom_rule_type = "azure-queue"
          metadata = {
            queueName   = "indexing-tasks"
            queueLength = "3"
          }
          authentication = [{
            secret_name       = "queue-connection-string"
            trigger_parameter = "connection"
          }]
        }
      }
  } : {})

  tags = local.tags
}

#-------------------------------------------------------------------------------
# Role Assignments - Container App to Storage
#-------------------------------------------------------------------------------
resource "azurerm_role_assignment" "chunker_to_storage_blob" {
  scope                = module.pipeline_storage.id
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = module.container_apps.container_apps["agentic-chunker"].identity.principal_id
}

#-------------------------------------------------------------------------------
# Role Assignments - Container App to ACR
#-------------------------------------------------------------------------------
resource "azurerm_role_assignment" "chunker_acr_pull" {
  scope                = module.container_registry.id
  role_definition_name = "AcrPull"
  principal_id         = module.container_apps.container_apps["agentic-chunker"].identity.principal_id
}

resource "azurerm_role_assignment" "search_interface_acr_pull" {
  count                = var.enable_search_interface ? 1 : 0
  scope                = module.container_registry.id
  role_definition_name = "AcrPull"
  principal_id         = local.search_interface_principal_id
}

resource "azurerm_role_assignment" "search_mcp_acr_pull" {
  count                = var.enable_search_interface ? 1 : 0
  scope                = module.container_registry.id
  role_definition_name = "AcrPull"
  principal_id         = local.search_mcp_principal_id
}

resource "azurerm_role_assignment" "index_manager_acr_pull" {
  count                = var.enable_index_manager ? 1 : 0
  scope                = module.container_registry.id
  role_definition_name = "AcrPull"
  principal_id         = local.index_manager_principal_id
}

#-------------------------------------------------------------------------------
# Role Assignments - Service Identities to Key Vault
# Defined here (not in key_vault module) to avoid circular dependencies:
# Container App needs Key Vault URI → Key Vault RBAC needs Container App principal_id
#-------------------------------------------------------------------------------
resource "azurerm_role_assignment" "chunker_kv_secrets" {
  scope                = module.key_vault.id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = module.container_apps.container_apps["agentic-chunker"].identity.principal_id
}

resource "azurerm_role_assignment" "search_interface_kv_secrets" {
  count                = var.enable_search_interface ? 1 : 0
  scope                = module.key_vault.id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = local.search_interface_principal_id
}

resource "azurerm_role_assignment" "search_mcp_kv_secrets" {
  count                = var.enable_search_interface ? 1 : 0
  scope                = module.key_vault.id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = local.search_mcp_principal_id
}

resource "azurerm_role_assignment" "index_manager_kv_secrets" {
  count                = var.enable_index_manager ? 1 : 0
  scope                = module.key_vault.id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = local.index_manager_principal_id
}

resource "azurerm_role_assignment" "index_manager_client_blob_reader" {
  count                = var.enable_index_manager ? 1 : 0
  scope                = module.client_storage.id
  role_definition_name = "Storage Blob Data Reader"
  principal_id         = local.index_manager_principal_id
}

resource "azurerm_role_assignment" "index_manager_pipeline_queue_contributor" {
  count                = var.enable_index_manager ? 1 : 0
  scope                = local.pipeline_storage_id
  role_definition_name = "Storage Queue Data Contributor"
  principal_id         = local.index_manager_principal_id
}

resource "azurerm_role_assignment" "index_manager_bridge_signal_queue_contributor" {
  count                = var.enable_index_manager && var.enable_function_app ? 1 : 0
  scope                = module.pipeline_bridge[0].storage_account_id
  role_definition_name = "Storage Queue Data Contributor"
  principal_id         = local.index_manager_principal_id
}

resource "azurerm_role_assignment" "index_manager_worker_app_contributor" {
  for_each = var.enable_index_manager ? toset(compact([
    try(module.container_apps.container_app_ids["extraction-worker"], null),
    try(module.container_apps.container_app_ids["chunking-worker"], null),
    try(module.container_apps.container_app_ids["field-extraction-worker"], null),
    try(module.container_apps.container_app_ids["embedding-worker"], null),
    try(module.container_apps.container_app_ids["anonymisation-worker-v2"], null),
    try(module.container_apps.container_app_ids["indexing-worker"], null),
  ])) : toset([])

  scope                = each.value
  role_definition_name = "Contributor"
  principal_id         = local.index_manager_principal_id
}

resource "azurerm_role_assignment" "func_kv_secrets" {
  count                = var.enable_function_app ? 1 : 0
  scope                = module.key_vault.id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = module.pipeline_bridge[0].principal_id
}

#-------------------------------------------------------------------------------
# Role Assignments - Extraction Worker
#-------------------------------------------------------------------------------
resource "azurerm_role_assignment" "extraction_worker_acr_pull" {
  count                = var.enable_extraction_pipeline ? 1 : 0
  scope                = module.container_registry.id
  role_definition_name = "AcrPull"
  principal_id         = local.extraction_worker_principal_id
}

resource "azurerm_role_assignment" "extraction_worker_kv_secrets" {
  count                = var.enable_extraction_pipeline ? 1 : 0
  scope                = module.key_vault.id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = local.extraction_worker_principal_id
}

resource "azurerm_role_assignment" "extraction_worker_client_blob_reader" {
  count                = var.enable_extraction_pipeline ? 1 : 0
  scope                = module.client_storage.id
  role_definition_name = "Storage Blob Data Reader"
  principal_id         = local.extraction_worker_principal_id
}

resource "azurerm_role_assignment" "extraction_worker_queue_contributor" {
  count                = var.enable_extraction_pipeline ? 1 : 0
  scope                = local.pipeline_storage_id
  role_definition_name = "Storage Queue Data Contributor"
  principal_id         = local.extraction_worker_principal_id
}

#-------------------------------------------------------------------------------
# Role Assignments - Chunking Worker
#-------------------------------------------------------------------------------
resource "azurerm_role_assignment" "chunking_worker_acr_pull" {
  count                = var.enable_extraction_pipeline ? 1 : 0
  scope                = module.container_registry.id
  role_definition_name = "AcrPull"
  principal_id         = local.chunking_worker_principal_id
}

resource "azurerm_role_assignment" "chunking_worker_kv_secrets" {
  count                = var.enable_extraction_pipeline ? 1 : 0
  scope                = module.key_vault.id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = local.chunking_worker_principal_id
}

resource "azurerm_role_assignment" "chunking_worker_queue_contributor" {
  count                = var.enable_extraction_pipeline ? 1 : 0
  scope                = local.pipeline_storage_id
  role_definition_name = "Storage Queue Data Contributor"
  principal_id         = local.chunking_worker_principal_id
}

#-------------------------------------------------------------------------------
# Role Assignments - Field Extraction Worker
#-------------------------------------------------------------------------------
resource "azurerm_role_assignment" "field_extraction_worker_acr_pull" {
  count                = var.enable_extraction_pipeline ? 1 : 0
  scope                = module.container_registry.id
  role_definition_name = "AcrPull"
  principal_id         = local.field_extraction_worker_principal_id
}

resource "azurerm_role_assignment" "field_extraction_worker_kv_secrets" {
  count                = var.enable_extraction_pipeline ? 1 : 0
  scope                = module.key_vault.id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = local.field_extraction_worker_principal_id
}

resource "azurerm_role_assignment" "field_extraction_worker_queue_contributor" {
  count                = var.enable_extraction_pipeline ? 1 : 0
  scope                = local.pipeline_storage_id
  role_definition_name = "Storage Queue Data Contributor"
  principal_id         = local.field_extraction_worker_principal_id
}

resource "azurerm_role_assignment" "field_extraction_worker_ai_services" {
  count                = (var.enable_extraction_pipeline && var.enable_ai_foundry) ? 1 : 0
  scope                = module.ai_services[0].id
  role_definition_name = "Cognitive Services OpenAI User"
  principal_id         = local.field_extraction_worker_principal_id
}

#-------------------------------------------------------------------------------
# Role Assignments - Embedding Worker
#-------------------------------------------------------------------------------
resource "azurerm_role_assignment" "embedding_worker_acr_pull" {
  count                = var.enable_extraction_pipeline ? 1 : 0
  scope                = module.container_registry.id
  role_definition_name = "AcrPull"
  principal_id         = local.embedding_worker_principal_id
}

resource "azurerm_role_assignment" "embedding_worker_kv_secrets" {
  count                = var.enable_extraction_pipeline ? 1 : 0
  scope                = module.key_vault.id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = local.embedding_worker_principal_id
}

resource "azurerm_role_assignment" "embedding_worker_queue_contributor" {
  count                = var.enable_extraction_pipeline ? 1 : 0
  scope                = local.pipeline_storage_id
  role_definition_name = "Storage Queue Data Contributor"
  principal_id         = local.embedding_worker_principal_id
}

resource "azurerm_role_assignment" "embedding_worker_ai_services" {
  count                = (var.enable_extraction_pipeline && var.enable_ai_foundry) ? 1 : 0
  scope                = module.ai_services[0].id
  role_definition_name = "Cognitive Services OpenAI User"
  principal_id         = local.embedding_worker_principal_id
}

#-------------------------------------------------------------------------------
# Role Assignments - Anonymisation Worker v2
#-------------------------------------------------------------------------------
resource "azurerm_role_assignment" "anonymisation_worker_v2_acr_pull" {
  count                = var.enable_extraction_pipeline ? 1 : 0
  scope                = module.container_registry.id
  role_definition_name = "AcrPull"
  principal_id         = local.anonymisation_worker_v2_principal_id
}

resource "azurerm_role_assignment" "anonymisation_worker_v2_kv_secrets" {
  count                = var.enable_extraction_pipeline ? 1 : 0
  scope                = module.key_vault.id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = local.anonymisation_worker_v2_principal_id
}

resource "azurerm_role_assignment" "anonymisation_worker_v2_queue_contributor" {
  count                = var.enable_extraction_pipeline ? 1 : 0
  scope                = local.pipeline_storage_id
  role_definition_name = "Storage Queue Data Contributor"
  principal_id         = local.anonymisation_worker_v2_principal_id
}

resource "azurerm_role_assignment" "anonymisation_worker_v2_ai_services" {
  count                = (var.enable_extraction_pipeline && var.enable_ai_foundry) ? 1 : 0
  scope                = module.ai_services[0].id
  role_definition_name = "Cognitive Services OpenAI User"
  principal_id         = local.anonymisation_worker_v2_principal_id
}

#-------------------------------------------------------------------------------
# Role Assignments - Indexing Worker
#-------------------------------------------------------------------------------
resource "azurerm_role_assignment" "indexing_worker_acr_pull" {
  count                = var.enable_extraction_pipeline && local.elasticsearch_ready ? 1 : 0
  scope                = module.container_registry.id
  role_definition_name = "AcrPull"
  principal_id         = local.indexing_worker_principal_id
}

resource "azurerm_role_assignment" "indexing_worker_kv_secrets" {
  count                = var.enable_extraction_pipeline && local.elasticsearch_ready ? 1 : 0
  scope                = module.key_vault.id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = local.indexing_worker_principal_id
}

resource "azurerm_role_assignment" "indexing_worker_queue_contributor" {
  count                = var.enable_extraction_pipeline && local.elasticsearch_ready ? 1 : 0
  scope                = local.pipeline_storage_id
  role_definition_name = "Storage Queue Data Contributor"
  principal_id         = local.indexing_worker_principal_id
}

#-------------------------------------------------------------------------------
# Azure SQL Database (Serverless)
#-------------------------------------------------------------------------------
module "mssql" {
  count  = var.enable_mssql ? 1 : 0
  source = "../../modules/mssql"

  name                   = "sql-${local.name_prefix}"
  resource_group_name    = azurerm_resource_group.main.name
  location               = azurerm_resource_group.main.location
  administrator_password = var.mssql_admin_password
  sku_name               = "GP_S_Gen5_4"
  min_capacity           = 0.5
  max_size_gb            = 24

  entra_admin_object_id    = "REDACTED-OBJECT-ID"
  entra_admin_display_name = "REDACTED Admin"

  databases = {
    datamanager = {}
  }

  allow_azure_services = true

  firewall_rules = [
    { name = "AllowAll", start_ip = "0.0.0.0", end_ip = "255.255.255.255" }
  ]

  tags = local.tags
}

#-------------------------------------------------------------------------------
# Application Insights (shared by Function Apps)
#-------------------------------------------------------------------------------
resource "azurerm_application_insights" "functions" {
  count               = var.enable_function_app ? 1 : 0
  name                = "appi-functions-${local.name_prefix}"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  application_type    = "other"

  tags = local.tags
}

#-------------------------------------------------------------------------------
# Pipeline Bridge Function App
#-------------------------------------------------------------------------------
module "pipeline_bridge" {
  count  = var.enable_function_app ? 1 : 0
  source = "../../modules/function-app/pipeline-bridge"

  name                 = "func-pipeline-bridge-${local.name_prefix}"
  service_plan_name    = "asp-pipeline-bridge-${local.name_prefix}"
  storage_account_name = "stREDACTEDfuncdev"
  resource_group_name  = azurerm_resource_group.main.name
  location             = azurerm_resource_group.main.location

  sql_connection_string = "@Microsoft.KeyVault(SecretUri=${module.key_vault.secret_uris["sql-connection-string"]})"

  # Pipeline queue account (queue names discovered from pipeline_steps table)
  queue_account_name = local.pipeline_account_name

  virtual_network_subnet_id              = module.networking.subnet_ids["functions"]
  application_insights_connection_string = var.enable_function_app_app_insights ? try(azurerm_application_insights.functions[0].connection_string, null) : null

  sentry_dsn         = local.effective_sentry_dsn
  sentry_environment = local.environment

  tags = local.tags
}

#-------------------------------------------------------------------------------
# Role Assignments - Function App to Client Storage
#-------------------------------------------------------------------------------
resource "azurerm_role_assignment" "func_to_client_storage_blob" {
  count                = var.enable_function_app ? 1 : 0
  scope                = module.client_storage.id
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = module.pipeline_bridge[0].principal_id
}

resource "azurerm_role_assignment" "sql_to_func_storage_queue" {
  count                = var.enable_function_app && var.enable_mssql ? 1 : 0
  scope                = module.pipeline_bridge[0].storage_account_id
  role_definition_name = "Storage Queue Data Contributor"
  principal_id         = module.mssql[0].principal_id
}

resource "azurerm_role_assignment" "func_to_extraction_queue_contributor" {
  count                = var.enable_function_app && var.enable_extraction_pipeline ? 1 : 0
  scope                = local.pipeline_storage_id
  role_definition_name = "Storage Queue Data Contributor"
  principal_id         = module.pipeline_bridge[0].principal_id
}

#-------------------------------------------------------------------------------
# AI Foundry Hub (Key Vault + Storage + Hub + Project)
#-------------------------------------------------------------------------------
module "ai_foundry_hub" {
  count  = var.enable_ai_foundry ? 1 : 0
  source = "../../modules/ai-foundry/hub"

  name                  = "aih-${local.name_prefix}"
  resource_group_name   = azurerm_resource_group.main.name
  location              = azurerm_resource_group.main.location
  friendly_name         = "AI Foundry Hub - ${local.name_prefix}"
  key_vault_name        = "kv-${local.name_prefix}"
  storage_account_name  = "stREDACTEDfoundrydev"
  project_name          = "aip-${local.name_prefix}"
  project_friendly_name = "AI Foundry Project - ${local.name_prefix}"

  tags = local.tags
}

#-------------------------------------------------------------------------------
# AI Services (OpenAI superset + model deployments)
#-------------------------------------------------------------------------------
module "ai_services" {
  count  = var.enable_ai_foundry ? 1 : 0
  source = "../../modules/ai-foundry/ai-services"

  name                  = "ais-${local.name_prefix}"
  resource_group_name   = azurerm_resource_group.main.name
  location              = azurerm_resource_group.main.location
  custom_subdomain_name = "ais-${local.name_prefix}"

  model_deployments = var.openai_model_deployments

  # In dev, allow public access and API keys for easier testing
  public_network_access        = var.enable_private_endpoints ? "Disabled" : "Enabled"
  local_authentication_enabled = true

  # Private endpoint
  enable_private_endpoint    = var.enable_private_endpoints
  private_endpoint_subnet_id = var.enable_private_endpoints ? module.networking.subnet_ids["private-endpoints"] : null

  tags = local.tags
}

# Note: Connection between AI Services and AI Foundry Hub is not yet supported
# in the azurerm provider. Create manually in the portal or via AzAPI if needed
# for AI Foundry portal visibility. See: github.com/hashicorp/terraform-provider-azurerm/issues/29188

#-------------------------------------------------------------------------------
# Workspace System (agent context delivery)
#-------------------------------------------------------------------------------
module "workspace" {
  count  = var.enable_workspace ? 1 : 0
  source = "../../modules/workspace"

  resource_group_name                      = azurerm_resource_group.main.name
  location                                 = azurerm_resource_group.main.location
  storage_account_name                     = "stREDACTEDwsdev"
  container_app_environment_id             = module.container_apps.environment_id
  container_app_environment_default_domain = module.container_apps.default_domain
  key_vault_id                             = module.key_vault.id
  key_vault_secret_uri_admin_token         = module.key_vault.secret_uris["ws-admin-token"]
  acr_id                                   = module.container_registry.id
  acr_login_server                         = module.container_registry.login_server
  ai_services_account_id                   = var.enable_ai_foundry ? module.ai_services[0].id : ""
  ai_services_endpoint                     = var.enable_ai_foundry ? module.ai_services[0].endpoint : ""
  sentry_dsn                               = local.effective_sentry_dsn
  sentry_environment                       = local.environment
  tags                                     = local.tags
}

#-------------------------------------------------------------------------------
# Role Assignment - CI/CD identity to Workspace Releases Storage
# The releases storage account has shared_access_key_enabled = false,
# so the OIDC SP needs Blob Data Contributor to upload CLI binaries.
#-------------------------------------------------------------------------------
resource "azurerm_role_assignment" "cicd_ws_releases_blob" {
  count                = var.enable_workspace ? 1 : 0
  scope                = module.workspace[0].releases_storage_account_id
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = data.azurerm_client_config.current.object_id
}

#-------------------------------------------------------------------------------
# VPN Gateway VM (WireGuard)
#-------------------------------------------------------------------------------
module "vpn_gateway" {
  count  = var.enable_vpn_gateway && var.vpn_ssh_public_key != "" ? 1 : 0
  source = "../../modules/vpn-gateway"

  name                = "vpn-sync-${local.name_prefix}"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location
  subnet_id           = module.networking.subnet_ids["private-endpoints"]

  ssh_public_key            = var.vpn_ssh_public_key
  remote_gateway_ip         = var.vpn_remote_gateway_ip
  remote_subnets            = var.vpn_remote_subnets
  remote_wg_public_key      = var.vpn_remote_wg_public_key
  wg_address                = "REDACTED"
  local_subnet              = "10.0.1.0/24"
  private_ip_address        = "10.0.1.5"
  allowed_ssh_ips           = ["REDACTED-IP/32", "REDACTED-IP/32", "REDACTED-IP-RANGE/24"]
  key_vault_name            = module.key_vault.name
  sentry_dsn                = local.effective_sentry_dsn
  sentry_environment        = local.environment
  sentry_traces_sample_rate = "1.0"
  enable_openvpn            = var.vpn_enable_openvpn

  tags = local.tags
}

# VPN VM needs Key Vault Secrets User to fetch .ovpn at boot
resource "azurerm_role_assignment" "vpn_kv_secrets" {
  count                = var.enable_vpn_gateway && var.vpn_ssh_public_key != "" ? 1 : 0
  scope                = module.key_vault.id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = module.vpn_gateway[0].principal_id
}

# VPN VM needs Storage Blob Data Contributor on client storage (sync-daemon uploads blobs)
resource "azurerm_role_assignment" "vpn_client_blob_contributor" {
  count                = var.enable_vpn_gateway && var.vpn_ssh_public_key != "" ? 1 : 0
  scope                = module.client_storage.id
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = module.vpn_gateway[0].principal_id
}

# VPN VM needs Storage Blob Data Reader on pipeline storage (sync-update fetches tarball)
resource "azurerm_role_assignment" "vpn_pipeline_blob_reader" {
  count                = var.enable_vpn_gateway && var.vpn_ssh_public_key != "" ? 1 : 0
  scope                = module.pipeline_storage.id
  role_definition_name = "Storage Blob Data Reader"
  principal_id         = module.vpn_gateway[0].principal_id
}

# CI/CD identity needs Blob Data Contributor on pipeline storage (deploy workflow uploads tarball)
resource "azurerm_role_assignment" "cicd_pipeline_blob_contributor" {
  scope                = module.pipeline_storage.id
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = data.azurerm_client_config.current.object_id
}

# Recreate SQL database user when the VM identity changes (ForceNew → new SID)
resource "null_resource" "vpn_sql_user" {
  count = var.enable_vpn_gateway && var.vpn_ssh_public_key != "" && var.enable_mssql ? 1 : 0

  triggers = {
    principal_id = module.vpn_gateway[0].principal_id
  }

  provisioner "local-exec" {
    command = <<-EOT
      sqlcmd -S sql-${local.name_prefix}.database.windows.net \
             -d datamanager \
             -U REDACTED \
             -P "$SQL_PASS" \
             -l 120 \
             -Q "
        IF EXISTS (SELECT 1 FROM sys.database_principals WHERE name = 'vpn-sync-${local.name_prefix}' AND type = 'E')
        BEGIN
          DROP USER [vpn-sync-${local.name_prefix}];
          PRINT 'Dropped stale user';
        END;
        CREATE USER [vpn-sync-${local.name_prefix}] FROM EXTERNAL PROVIDER;
        ALTER ROLE db_datareader ADD MEMBER [vpn-sync-${local.name_prefix}];
        ALTER ROLE db_datawriter ADD MEMBER [vpn-sync-${local.name_prefix}];
        GRANT EXECUTE TO [vpn-sync-${local.name_prefix}];
        PRINT 'User recreated with current SID';
      "
    EOT
    environment = {
      SQL_PASS = var.mssql_admin_password
    }
  }
}
