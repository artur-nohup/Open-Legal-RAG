#===============================================================================
# Container Apps Module - Outputs
#===============================================================================

output "environment_id" {
  description = "The ID of the Container Apps environment"
  value       = azurerm_container_app_environment.this.id
}

output "environment_name" {
  description = "The name of the Container Apps environment"
  value       = azurerm_container_app_environment.this.name
}

output "default_domain" {
  description = "The default domain of the Container Apps environment"
  value       = azurerm_container_app_environment.this.default_domain
}

output "static_ip" {
  description = "The static IP of the Container Apps environment"
  value       = azurerm_container_app_environment.this.static_ip_address
}

output "log_analytics_workspace_id" {
  description = "The ID of the Log Analytics workspace"
  value       = var.create_log_analytics ? azurerm_log_analytics_workspace.this[0].id : var.log_analytics_workspace_id
}

output "container_apps" {
  description = "Map of container app names to their details"
  value = {
    for k, v in azurerm_container_app.apps : k => {
      id                    = v.id
      name                  = v.name
      latest_revision_fqdn  = v.latest_revision_fqdn
      latest_revision_name  = v.latest_revision_name
      outbound_ip_addresses = v.outbound_ip_addresses
      identity = {
        principal_id = v.identity[0].principal_id
        tenant_id    = v.identity[0].tenant_id
      }
    }
  }
}

output "container_app_fqdns" {
  description = "Map of container app names to their stable ingress FQDNs"
  value       = { for k, v in azurerm_container_app.apps : k => v.ingress[0].fqdn if length(v.ingress) > 0 }
}

output "container_app_ids" {
  description = "Map of container app names to their resource IDs"
  value       = { for k, v in azurerm_container_app.apps : k => v.id }
}
