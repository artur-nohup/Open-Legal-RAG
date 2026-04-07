#===============================================================================
# AI Foundry Hub Module - Outputs
#===============================================================================

#-------------------------------------------------------------------------------
# Hub
#-------------------------------------------------------------------------------

output "id" {
  description = "The ID of the AI Foundry Hub"
  value       = azurerm_ai_foundry.this.id
}

output "name" {
  description = "The name of the AI Foundry Hub"
  value       = azurerm_ai_foundry.this.name
}

output "identity" {
  description = "Managed identity of the AI Foundry Hub"
  value = {
    type         = azurerm_ai_foundry.this.identity[0].type
    principal_id = azurerm_ai_foundry.this.identity[0].principal_id
    tenant_id    = azurerm_ai_foundry.this.identity[0].tenant_id
  }
}

output "principal_id" {
  description = "Principal ID of the Hub managed identity"
  value       = azurerm_ai_foundry.this.identity[0].principal_id
}

#-------------------------------------------------------------------------------
# Project
#-------------------------------------------------------------------------------

output "project_id" {
  description = "The ID of the AI Foundry Project"
  value       = azurerm_ai_foundry_project.this.id
}

output "project_name" {
  description = "The name of the AI Foundry Project"
  value       = azurerm_ai_foundry_project.this.name
}

#-------------------------------------------------------------------------------
# Key Vault
#-------------------------------------------------------------------------------

output "key_vault_id" {
  description = "The ID of the Key Vault"
  value       = azurerm_key_vault.this.id
}

output "key_vault_name" {
  description = "The name of the Key Vault"
  value       = azurerm_key_vault.this.name
}

#-------------------------------------------------------------------------------
# Storage Account
#-------------------------------------------------------------------------------

output "storage_account_id" {
  description = "The ID of the Hub storage account"
  value       = azurerm_storage_account.this.id
}

output "storage_account_name" {
  description = "The name of the Hub storage account"
  value       = azurerm_storage_account.this.name
}
