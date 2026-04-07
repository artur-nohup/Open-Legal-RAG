#===============================================================================
# Azure AI Search Module - Outputs
#===============================================================================

output "id" {
  description = "The ID of the Azure AI Search service"
  value       = azurerm_search_service.this.id
}

output "name" {
  description = "The name of the Azure AI Search service"
  value       = azurerm_search_service.this.name
}

output "endpoint" {
  description = "The endpoint URL of the search service"
  value       = "https://${azurerm_search_service.this.name}.search.windows.net"
}

# Admin and query keys are intentionally NOT exported to avoid storing secrets
# in Terraform state. Retrieve them on demand via:
#   az search admin-key show --service-name <name> --resource-group <rg>
#   az search query-key list --service-name <name> --resource-group <rg>

output "identity" {
  description = "Managed identity of the search service"
  value = {
    type         = azurerm_search_service.this.identity[0].type
    principal_id = azurerm_search_service.this.identity[0].principal_id
    tenant_id    = azurerm_search_service.this.identity[0].tenant_id
  }
}

output "principal_id" {
  description = "Principal ID of the managed identity"
  value       = azurerm_search_service.this.identity[0].principal_id
}

output "private_endpoint_id" {
  description = "The ID of the private endpoint (if created)"
  value       = var.enable_private_endpoint ? azurerm_private_endpoint.search[0].id : null
}
