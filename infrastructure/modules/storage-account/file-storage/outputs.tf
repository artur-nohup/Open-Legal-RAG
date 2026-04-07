#===============================================================================
# Premium File Storage Module - Outputs
#===============================================================================

output "id" {
  description = "ID of the storage account"
  value       = azurerm_storage_account.this.id
}

output "name" {
  description = "Name of the storage account"
  value       = azurerm_storage_account.this.name
}

output "primary_access_key" {
  description = "Primary access key (used by Container App environment storage binding)"
  value       = azurerm_storage_account.this.primary_access_key
  sensitive   = true
}

output "file_share_names" {
  description = "Map of created file share names"
  value       = { for k, v in azurerm_storage_share.shares : k => v.name }
}
