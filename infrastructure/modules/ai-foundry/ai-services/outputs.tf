#===============================================================================
# AI Services Module - Outputs
#===============================================================================

output "id" {
  description = "The ID of the AI Services account"
  value       = azurerm_ai_services.this.id
}

output "name" {
  description = "The name of the AI Services account"
  value       = azurerm_ai_services.this.name
}

output "endpoint" {
  description = "The endpoint URL of the AI Services account"
  value       = azurerm_ai_services.this.endpoint
}

output "identity" {
  description = "Managed identity of the AI Services account"
  value = {
    type         = azurerm_ai_services.this.identity[0].type
    principal_id = azurerm_ai_services.this.identity[0].principal_id
    tenant_id    = azurerm_ai_services.this.identity[0].tenant_id
  }
}

output "principal_id" {
  description = "Principal ID of the managed identity"
  value       = azurerm_ai_services.this.identity[0].principal_id
}

output "private_endpoint_id" {
  description = "The ID of the private endpoint (if created)"
  value       = var.enable_private_endpoint ? azurerm_private_endpoint.this[0].id : null
}
