#===============================================================================
# AI Foundry Hub Module
# Provisions AI Foundry Hub with Key Vault, Storage Account, and Project
#===============================================================================

data "azurerm_client_config" "current" {}

#-------------------------------------------------------------------------------
# Key Vault (required by AI Foundry Hub)
#-------------------------------------------------------------------------------
resource "azurerm_key_vault" "this" {
  name                       = var.key_vault_name
  location                   = var.location
  resource_group_name        = var.resource_group_name
  tenant_id                  = data.azurerm_client_config.current.tenant_id
  sku_name                   = "standard"
  purge_protection_enabled   = true
  soft_delete_retention_days = 7

  tags = var.tags
}

#-------------------------------------------------------------------------------
# Storage Account (required by AI Foundry Hub for internal artifacts)
#-------------------------------------------------------------------------------
resource "azurerm_storage_account" "this" {
  name                     = var.storage_account_name
  location                 = var.location
  resource_group_name      = var.resource_group_name
  account_tier             = "Standard"
  account_replication_type = "LRS"

  tags = var.tags
}

#-------------------------------------------------------------------------------
# AI Foundry Hub
#-------------------------------------------------------------------------------
resource "azurerm_ai_foundry" "this" {
  name                = var.name
  location            = var.location
  resource_group_name = var.resource_group_name
  key_vault_id        = azurerm_key_vault.this.id
  storage_account_id  = azurerm_storage_account.this.id
  friendly_name       = var.friendly_name

  identity {
    type = "SystemAssigned"
  }

  tags = var.tags
}

#-------------------------------------------------------------------------------
# AI Foundry Project
#-------------------------------------------------------------------------------
resource "azurerm_ai_foundry_project" "this" {
  name               = var.project_name
  location           = azurerm_ai_foundry.this.location
  ai_services_hub_id = azurerm_ai_foundry.this.id
  friendly_name      = var.project_friendly_name

  identity {
    type = "SystemAssigned"
  }

  tags = var.tags
}
