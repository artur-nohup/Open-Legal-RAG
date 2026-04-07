#===============================================================================
# Entra ID Authentication Module - Outputs
#===============================================================================

output "client_id" {
  description = "Client ID (Application ID) of the App Registration"
  value       = azuread_application.this.client_id
}

output "client_secret_value" {
  description = "Client secret value for Easy Auth configuration"
  value       = azuread_application_password.this.value
  sensitive   = true
}

output "application_object_id" {
  description = "Object ID of the App Registration"
  value       = azuread_application.this.object_id
}

output "service_principal_id" {
  description = "Object ID of the Service Principal"
  value       = azuread_service_principal.this.object_id
}

output "tenant_id" {
  description = "Tenant ID of the current Entra ID directory"
  value       = data.azuread_client_config.current.tenant_id
}
