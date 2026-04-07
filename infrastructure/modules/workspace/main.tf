#===============================================================================
# Workspace Module
# Provisions storage, orchestrator Container App, and worker Container App Job
# for the workspace system (agent context delivery).
#===============================================================================

#-------------------------------------------------------------------------------
# Storage Account — Premium FileStorage (SSD-backed file shares)
#-------------------------------------------------------------------------------
resource "azurerm_storage_account" "this" {
  name                            = var.storage_account_name
  resource_group_name             = var.resource_group_name
  location                        = var.location
  account_tier                    = "Premium"
  account_replication_type        = "LRS"
  account_kind                    = "FileStorage"
  min_tls_version                 = "TLS1_2"
  allow_nested_items_to_be_public = false
  shared_access_key_enabled       = true
  https_traffic_only_enabled      = true

  tags = var.tags
}

#-------------------------------------------------------------------------------
# File Share (single share — one folder per task)
#-------------------------------------------------------------------------------
resource "azurerm_storage_share" "ws_data" {
  name               = "ws-data"
  storage_account_id = azurerm_storage_account.this.id
  quota              = 100
}

#-------------------------------------------------------------------------------
# Storage Account — Standard (blob container for CLI releases)
#-------------------------------------------------------------------------------
resource "azurerm_storage_account" "releases" {
  name                            = "${var.storage_account_name}rel"
  resource_group_name             = var.resource_group_name
  location                        = var.location
  account_tier                    = "Standard"
  account_replication_type        = "LRS"
  account_kind                    = "StorageV2"
  min_tls_version                 = "TLS1_2"
  allow_nested_items_to_be_public = true
  shared_access_key_enabled       = false
  https_traffic_only_enabled      = true

  tags = var.tags
}

#-------------------------------------------------------------------------------
# Blob Container (CLI binary releases — public read access for install scripts)
#-------------------------------------------------------------------------------
resource "azurerm_storage_container" "ws_releases" {
  name                  = "ws-releases"
  storage_account_id    = azurerm_storage_account.releases.id
  container_access_type = "blob"
}

#-------------------------------------------------------------------------------
# Container App Environment Storage Binding
#-------------------------------------------------------------------------------
resource "azurerm_container_app_environment_storage" "ws_data" {
  name                         = "ws-data"
  container_app_environment_id = var.container_app_environment_id
  account_name                 = azurerm_storage_account.this.name
  share_name                   = azurerm_storage_share.ws_data.name
  access_key                   = azurerm_storage_account.this.primary_access_key
  access_mode                  = "ReadWrite"
}

#-------------------------------------------------------------------------------
# Orchestrator Container App
#-------------------------------------------------------------------------------
resource "azurerm_container_app" "orchestrator" {
  name                         = "ws-orchestrator"
  resource_group_name          = var.resource_group_name
  container_app_environment_id = var.container_app_environment_id
  revision_mode                = "Single"

  identity {
    type = "SystemAssigned"
  }

  template {
    min_replicas = 0
    max_replicas = 1

    container {
      name   = "ws-orchestrator"
      image  = "mcr.microsoft.com/k8se/quickstart:latest"
      cpu    = 0.25
      memory = "0.5Gi"

      env {
        name  = "STORAGE_ACCOUNT_NAME"
        value = azurerm_storage_account.this.name
      }

      env {
        name  = "RESOURCE_GROUP"
        value = var.resource_group_name
      }

      env {
        name  = "JOB_NAME"
        value = "ws-worker"
      }

      env {
        name        = "WS_ADMIN_TOKEN"
        secret_name = "ws-admin-token"
      }

      env {
        name  = "WS_DATA_MOUNT"
        value = "/mnt/ws-data"
      }

      env {
        name  = "SENTRY_DSN"
        value = var.sentry_dsn
      }

      env {
        name  = "SENTRY_ENVIRONMENT"
        value = var.sentry_environment
      }

      env {
        name  = "SENTRY_TRACES_SAMPLE_RATE"
        value = "1.0"
      }

      volume_mounts {
        name = "ws-data-volume"
        path = "/mnt/ws-data"
      }
    }

    volume {
      name         = "ws-data-volume"
      storage_name = "ws-data"
      storage_type = "AzureFile"
    }
  }

  ingress {
    external_enabled = true
    target_port      = 8000
    transport        = "auto"

    traffic_weight {
      percentage      = 100
      latest_revision = true
    }
  }

  secret {
    name                = "ws-admin-token"
    key_vault_secret_id = var.key_vault_secret_uri_admin_token
    identity            = "System"
  }

  # Image, registry, and IP restrictions are managed outside Terraform:
  # - Image + registry: managed by CI/CD deploy workflow
  # - IP restrictions: managed via Azure CLI
  lifecycle {
    ignore_changes = [
      template[0].container[0].image,
      registry,
      ingress[0].ip_security_restriction,
    ]
  }

  tags = var.tags

  depends_on = [
    azurerm_container_app_environment_storage.ws_data,
  ]
}

#-------------------------------------------------------------------------------
# Worker Container App Job
#-------------------------------------------------------------------------------
resource "azurerm_container_app_job" "worker" {
  name                         = "ws-worker"
  resource_group_name          = var.resource_group_name
  location                     = var.location
  container_app_environment_id = var.container_app_environment_id
  replica_timeout_in_seconds   = 7800

  identity {
    type = "SystemAssigned"
  }

  manual_trigger_config {
    parallelism              = 1
    replica_completion_count = 1
  }

  template {
    container {
      name   = "ws-worker"
      image  = "mcr.microsoft.com/k8se/quickstart:latest"
      cpu    = 0.25
      memory = "0.5Gi"

      env {
        name  = "ORCHESTRATOR_URL"
        value = "https://ws-orchestrator.${var.container_app_environment_default_domain}"
      }

      env {
        name  = "STORAGE_ACCOUNT_NAME"
        value = azurerm_storage_account.this.name
      }

      env {
        name  = "WS_DATA_MOUNT"
        value = "/mnt/ws-data"
      }

      env {
        name  = "AZURE_OPENAI_ENDPOINT"
        value = var.ai_services_endpoint
      }

      env {
        name  = "SENTRY_DSN"
        value = var.sentry_dsn
      }

      env {
        name  = "SENTRY_ENVIRONMENT"
        value = var.sentry_environment
      }

      env {
        name  = "SENTRY_TRACES_SAMPLE_RATE"
        value = "1.0"
      }

      volume_mounts {
        name = "ws-data-volume"
        path = "/mnt/ws-data"
      }
    }

    volume {
      name         = "ws-data-volume"
      storage_name = "ws-data"
      storage_type = "AzureFile"
    }
  }

  # Image and registry are managed outside Terraform by CI/CD deploy workflow
  lifecycle {
    ignore_changes = [
      template[0].container[0].image,
      registry,
    ]
  }

  tags = var.tags

  depends_on = [
    azurerm_container_app_environment_storage.ws_data,
  ]
}

#-------------------------------------------------------------------------------
# Role Assignments - Orchestrator
#-------------------------------------------------------------------------------
resource "azurerm_role_assignment" "orchestrator_kv_secrets" {
  scope                = var.key_vault_id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = azurerm_container_app.orchestrator.identity[0].principal_id
}

resource "azurerm_role_assignment" "orchestrator_acr_pull" {
  scope                = var.acr_id
  role_definition_name = "AcrPull"
  principal_id         = azurerm_container_app.orchestrator.identity[0].principal_id
}

resource "azurerm_role_assignment" "orchestrator_job_contributor" {
  scope                = azurerm_container_app_job.worker.id
  role_definition_name = "Contributor"
  principal_id         = azurerm_container_app.orchestrator.identity[0].principal_id
}

#-------------------------------------------------------------------------------
# Role Assignments - Worker Job
#-------------------------------------------------------------------------------

resource "azurerm_role_assignment" "worker_kv_secrets" {
  scope                = var.key_vault_id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = azurerm_container_app_job.worker.identity[0].principal_id
}

resource "azurerm_role_assignment" "worker_acr_pull" {
  scope                = var.acr_id
  role_definition_name = "AcrPull"
  principal_id         = azurerm_container_app_job.worker.identity[0].principal_id
}

resource "azurerm_role_assignment" "worker_ai_services" {
  count                = var.ai_services_account_id != "" ? 1 : 0
  scope                = var.ai_services_account_id
  role_definition_name = "Cognitive Services OpenAI User"
  principal_id         = azurerm_container_app_job.worker.identity[0].principal_id
}
