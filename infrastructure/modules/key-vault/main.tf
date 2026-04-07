#===============================================================================
# Key Vault Module
# Provisions a Key Vault with RBAC authorization and role assignments for
# service identities. Secret values are seeded externally (CLI/portal),
# keeping them out of Terraform state.
#===============================================================================

data "azurerm_client_config" "current" {}

#-------------------------------------------------------------------------------
# Key Vault
#-------------------------------------------------------------------------------
resource "azurerm_key_vault" "this" {
  name                       = var.name
  location                   = var.location
  resource_group_name        = var.resource_group_name
  tenant_id                  = data.azurerm_client_config.current.tenant_id
  sku_name                   = "standard"
  rbac_authorization_enabled = true

  soft_delete_retention_days    = var.soft_delete_retention_days
  purge_protection_enabled      = var.purge_protection_enabled
  public_network_access_enabled = var.public_network_access_enabled

  dynamic "network_acls" {
    for_each = var.network_acls != null ? [var.network_acls] : []
    content {
      bypass                     = network_acls.value.bypass
      default_action             = network_acls.value.default_action
      ip_rules                   = network_acls.value.ip_rules
      virtual_network_subnet_ids = network_acls.value.virtual_network_subnet_ids
    }
  }

  tags = var.tags
}

#-------------------------------------------------------------------------------
# RBAC: Key Vault Secrets User (read-only, for service identities)
#-------------------------------------------------------------------------------
resource "azurerm_role_assignment" "secrets_user" {
  for_each = var.secrets_users

  scope                = azurerm_key_vault.this.id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = each.value
}

#-------------------------------------------------------------------------------
# RBAC: Key Vault Secrets Officer (read/write, for CI/CD and admin identities)
#-------------------------------------------------------------------------------
resource "azurerm_role_assignment" "secrets_officer" {
  for_each = var.secrets_officers

  scope                = azurerm_key_vault.this.id
  role_definition_name = "Key Vault Secrets Officer"
  principal_id         = each.value
}
