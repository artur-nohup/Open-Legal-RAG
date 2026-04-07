#===============================================================================
# Sweden Central GPU Environment
# Minimal Container Apps Environment for GPU workload profiles
#===============================================================================

locals {
  name_prefix = "${var.project_name}-gpu"
  tags = {
    Environment = "gpu"
    Project     = var.project_name
    ManagedBy   = "Terraform"
    Repository  = "REDACTED_repo"
    Region      = var.location
  }
}

#---------------------------------------------------------------
# Resource Group
#---------------------------------------------------------------
resource "azurerm_resource_group" "gpu" {
  name     = "rg-${local.name_prefix}-${var.location}"
  location = var.location
  tags     = local.tags
}

#---------------------------------------------------------------
# Log Analytics (required for Container Apps Environment)
#---------------------------------------------------------------
resource "azurerm_log_analytics_workspace" "gpu" {
  name                = "log-${local.name_prefix}"
  location            = azurerm_resource_group.gpu.location
  resource_group_name = azurerm_resource_group.gpu.name
  sku                 = "PerGB2018"
  retention_in_days   = 30
  tags                = local.tags
}

#---------------------------------------------------------------
# Container Apps Environment (workload profiles enabled)
#---------------------------------------------------------------
resource "azurerm_container_app_environment" "gpu" {
  name                       = "cae-${local.name_prefix}"
  location                   = azurerm_resource_group.gpu.location
  resource_group_name        = azurerm_resource_group.gpu.name
  log_analytics_workspace_id = azurerm_log_analytics_workspace.gpu.id
  tags                       = local.tags

  workload_profile {
    name                  = "Consumption"
    workload_profile_type = "Consumption"
  }

  lifecycle {
    ignore_changes = [
      infrastructure_resource_group_name,
    ]
  }
}
