#===============================================================================
# Networking Module
# Provisions Virtual Network with subnets for private endpoints and apps
#===============================================================================

resource "azurerm_virtual_network" "this" {
  name                = var.name
  resource_group_name = var.resource_group_name
  location            = var.location
  address_space       = var.address_space

  tags = var.tags
}

#-------------------------------------------------------------------------------
# Subnets
#-------------------------------------------------------------------------------

resource "azurerm_subnet" "subnets" {
  for_each = var.subnets

  name                 = each.key
  resource_group_name  = var.resource_group_name
  virtual_network_name = azurerm_virtual_network.this.name
  address_prefixes     = each.value.address_prefixes
  service_endpoints    = each.value.service_endpoints

  # Required for private endpoints
  private_endpoint_network_policies = lookup(each.value, "private_endpoint_network_policies", "Disabled")

  # Required for service delegation (e.g., Container Apps, App Service)
  dynamic "delegation" {
    for_each = lookup(each.value, "delegation", null) != null ? [each.value.delegation] : []
    content {
      name = delegation.value.name
      service_delegation {
        name    = delegation.value.service_delegation_name
        actions = delegation.value.service_delegation_actions
      }
    }
  }
}

#-------------------------------------------------------------------------------
# Network Security Groups
#-------------------------------------------------------------------------------

resource "azurerm_network_security_group" "subnets" {
  for_each = { for k, v in var.subnets : k => v if lookup(v, "create_nsg", true) }

  name                = "nsg-${each.key}"
  resource_group_name = var.resource_group_name
  location            = var.location

  tags = var.tags
}

resource "azurerm_subnet_network_security_group_association" "subnets" {
  for_each = { for k, v in var.subnets : k => v if lookup(v, "create_nsg", true) }

  subnet_id                 = azurerm_subnet.subnets[each.key].id
  network_security_group_id = azurerm_network_security_group.subnets[each.key].id
}

#-------------------------------------------------------------------------------
# Private DNS Zones
#-------------------------------------------------------------------------------

resource "azurerm_private_dns_zone" "zones" {
  for_each = var.private_dns_zones

  name                = each.value
  resource_group_name = var.resource_group_name

  tags = var.tags
}

resource "azurerm_private_dns_zone_virtual_network_link" "links" {
  for_each = var.private_dns_zones

  name                  = "${var.name}-link"
  resource_group_name   = var.resource_group_name
  private_dns_zone_name = azurerm_private_dns_zone.zones[each.key].name
  virtual_network_id    = azurerm_virtual_network.this.id
  registration_enabled  = false

  tags = var.tags
}
