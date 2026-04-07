#===============================================================================
# Pipeline Enqueue Function App
# Flex Consumption (FC1) Linux Python function that:
# 1. Drains staging tables → sends messages to Storage Queues
#    (queue names discovered from pipeline_steps table)
# 2. Daily reconciliation + cleanup of staging tables
#===============================================================================

#-------------------------------------------------------------------------------
# Storage Account (function runtime + deployment artifacts)
#-------------------------------------------------------------------------------
resource "azurerm_storage_account" "func" {
  name                            = var.storage_account_name
  resource_group_name             = var.resource_group_name
  location                        = var.location
  account_tier                    = "Standard"
  account_replication_type        = "LRS"
  min_tls_version                 = "TLS1_2"
  allow_nested_items_to_be_public = false
  https_traffic_only_enabled      = true

  tags = var.tags
}

resource "azurerm_storage_container" "deployments" {
  name                  = "function-deployments"
  storage_account_id    = azurerm_storage_account.func.id
  container_access_type = "private"
}

#-------------------------------------------------------------------------------
# Bridge Signal Queue (wakeup trigger for pipeline queue processing)
#-------------------------------------------------------------------------------
resource "azurerm_storage_queue" "bridge_signal" {
  name                 = "bridge-signal"
  storage_account_name = azurerm_storage_account.func.name
}

#-------------------------------------------------------------------------------
# App Service Plan (Flex Consumption FC1)
#-------------------------------------------------------------------------------
resource "azurerm_service_plan" "this" {
  name                = var.service_plan_name
  resource_group_name = var.resource_group_name
  location            = var.location
  os_type             = "Linux"
  sku_name            = "FC1"

  tags = var.tags
}

#-------------------------------------------------------------------------------
# Function App (Flex Consumption)
#-------------------------------------------------------------------------------
resource "azurerm_function_app_flex_consumption" "this" {
  name                = var.name
  resource_group_name = var.resource_group_name
  location            = var.location
  service_plan_id     = azurerm_service_plan.this.id

  storage_container_type      = "blobContainer"
  storage_container_endpoint  = "${azurerm_storage_account.func.primary_blob_endpoint}${azurerm_storage_container.deployments.name}"
  storage_authentication_type = "StorageAccountConnectionString"
  storage_access_key          = azurerm_storage_account.func.primary_access_key

  runtime_name           = "python"
  runtime_version        = "3.11"
  maximum_instance_count = 40
  instance_memory_in_mb  = 2048

  identity {
    type = "SystemAssigned"
  }

  virtual_network_subnet_id = var.virtual_network_subnet_id

  site_config {}

  app_settings = merge(
    {
      SqlConnectionString    = var.sql_connection_string
      QueueStorageConnection = azurerm_storage_account.func.primary_connection_string
      QUEUE_ACCOUNT_NAME     = var.queue_account_name
      BRIDGE_SIGNAL_QUEUE    = azurerm_storage_queue.bridge_signal.name
      WEBSITE_TIME_ZONE      = "Europe/Berlin"
    },
    var.application_insights_connection_string != null ? {
      APPLICATIONINSIGHTS_CONNECTION_STRING = var.application_insights_connection_string
    } : {},
    var.sentry_dsn != "" ? {
      SENTRY_DSN         = var.sentry_dsn
      SENTRY_ENVIRONMENT = var.sentry_environment
    } : {}
  )

  tags = var.tags
}
