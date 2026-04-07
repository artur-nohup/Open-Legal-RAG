#===============================================================================
# Azure AI Search Module
# Provisions Azure Cognitive Search service with optional private endpoint
#===============================================================================

resource "azurerm_search_service" "this" {
  name                          = var.name
  resource_group_name           = var.resource_group_name
  location                      = var.location
  sku                           = var.sku
  replica_count                 = var.replica_count
  partition_count               = var.partition_count
  public_network_access_enabled = var.public_network_access_enabled
  local_authentication_enabled  = var.local_authentication_enabled
  authentication_failure_mode   = var.local_authentication_enabled ? "http401WithBearerChallenge" : null
  allowed_ips                   = var.allowed_ips

  # Semantic search capability (requires standard tier or higher)
  semantic_search_sku = var.sku != "free" && var.sku != "basic" ? var.semantic_search_sku : null

  identity {
    type = "SystemAssigned"
  }

  tags = var.tags
}

#-------------------------------------------------------------------------------
# Private Endpoint (optional)
#-------------------------------------------------------------------------------
resource "azurerm_private_endpoint" "search" {
  count               = var.enable_private_endpoint ? 1 : 0
  name                = "${var.name}-pe"
  location            = var.location
  resource_group_name = var.resource_group_name
  subnet_id           = var.private_endpoint_subnet_id

  private_service_connection {
    name                           = "${var.name}-psc"
    private_connection_resource_id = azurerm_search_service.this.id
    subresource_names              = ["searchService"]
    is_manual_connection           = false
  }

  dynamic "private_dns_zone_group" {
    for_each = var.private_dns_zone_id != null ? [1] : []
    content {
      name                 = "default"
      private_dns_zone_ids = [var.private_dns_zone_id]
    }
  }

  tags = var.tags
}

#-------------------------------------------------------------------------------
# Diagnostic Settings (optional)
#-------------------------------------------------------------------------------
resource "azurerm_monitor_diagnostic_setting" "search" {
  count                      = var.log_analytics_workspace_id != null ? 1 : 0
  name                       = "${var.name}-diag"
  target_resource_id         = azurerm_search_service.this.id
  log_analytics_workspace_id = var.log_analytics_workspace_id

  enabled_log {
    category = "OperationLogs"
  }

  metric {
    category = "AllMetrics"
    enabled  = true
  }
}
