#===============================================================================
# Pipeline Storage Module - Outputs
#===============================================================================

output "id" {
  description = "ID of the storage account"
  value       = azurerm_storage_account.this.id
}

output "name" {
  description = "Name of the storage account"
  value       = azurerm_storage_account.this.name
}

output "primary_connection_string" {
  description = "Primary connection string (used by KEDA scaler)"
  value       = azurerm_storage_account.this.primary_connection_string
  sensitive   = true
}

output "primary_access_key" {
  description = "Primary access key (used by Container App environment storage binding)"
  value       = azurerm_storage_account.this.primary_access_key
  sensitive   = true
}
