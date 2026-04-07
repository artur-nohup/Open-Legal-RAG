#===============================================================================
# Key Vault Module - Outputs
#===============================================================================

output "id" {
  description = "The ID of the Key Vault"
  value       = azurerm_key_vault.this.id
}

output "name" {
  description = "The name of the Key Vault"
  value       = azurerm_key_vault.this.name
}

output "vault_uri" {
  description = "The URI of the Key Vault"
  value       = azurerm_key_vault.this.vault_uri
}

output "secret_uris" {
  description = "Map of secret name -> versionless Key Vault secret URI (for Container App / Function App references)"
  value       = { for name in var.secret_names : name => "${azurerm_key_vault.this.vault_uri}secrets/${name}" }
}
