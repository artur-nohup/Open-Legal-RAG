#===============================================================================
# AI Services Module
# Provisions Azure AI Services account with model deployments
# and optional private endpoint
#===============================================================================

#-------------------------------------------------------------------------------
# AI Services Account
#-------------------------------------------------------------------------------
resource "azurerm_ai_services" "this" {
  name                  = var.name
  location              = var.location
  resource_group_name   = var.resource_group_name
  sku_name              = var.sku_name
  custom_subdomain_name = var.custom_subdomain_name

  local_authentication_enabled = var.local_authentication_enabled
  public_network_access        = var.public_network_access

  identity {
    type = "SystemAssigned"
  }

  tags = var.tags
}

#-------------------------------------------------------------------------------
# Model Deployments
#-------------------------------------------------------------------------------
resource "azurerm_cognitive_deployment" "this" {
  for_each = var.model_deployments

  name                 = each.key
  cognitive_account_id = azurerm_ai_services.this.id

  model {
    format  = each.value.format
    name    = each.value.model_name
    version = each.value.model_version
  }

  sku {
    name     = each.value.sku_name
    capacity = each.value.sku_capacity
  }

  version_upgrade_option = each.value.version_upgrade_option
}

#-------------------------------------------------------------------------------
# Private Endpoint (optional)
#-------------------------------------------------------------------------------
resource "azurerm_private_endpoint" "this" {
  count               = var.enable_private_endpoint ? 1 : 0
  name                = "${var.name}-pe"
  location            = var.location
  resource_group_name = var.resource_group_name
  subnet_id           = var.private_endpoint_subnet_id

  private_service_connection {
    name                           = "${var.name}-psc"
    private_connection_resource_id = azurerm_ai_services.this.id
    subresource_names              = ["account"]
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
