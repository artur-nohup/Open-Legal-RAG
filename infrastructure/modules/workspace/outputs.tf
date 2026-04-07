#===============================================================================
# Workspace Module - Outputs
#===============================================================================

output "storage_account_id" {
  description = "ID of the workspace storage account"
  value       = azurerm_storage_account.this.id
}

output "storage_account_name" {
  description = "Name of the workspace storage account"
  value       = azurerm_storage_account.this.name
}

output "orchestrator_principal_id" {
  description = "Principal ID of the orchestrator managed identity"
  value       = azurerm_container_app.orchestrator.identity[0].principal_id
}

output "worker_principal_id" {
  description = "Principal ID of the worker job managed identity"
  value       = azurerm_container_app_job.worker.identity[0].principal_id
}

output "orchestrator_fqdn" {
  description = "FQDN of the orchestrator ingress"
  value       = azurerm_container_app.orchestrator.ingress[0].fqdn
}

output "releases_storage_account_id" {
  description = "ID of the releases storage account (Standard StorageV2 for CLI binaries)"
  value       = azurerm_storage_account.releases.id
}

output "entra_client_id" {
  description = "Client ID of the Entra ID App Registration (empty if not enabled)"
  value       = var.enable_entra_auth ? azuread_application.ws[0].client_id : ""
}
