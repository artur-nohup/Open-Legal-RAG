#===============================================================================
# Outputs
# Sweden Central GPU Environment
#===============================================================================

output "resource_group_name" {
  description = "Resource group name"
  value       = azurerm_resource_group.gpu.name
}

output "container_apps_environment_id" {
  description = "Container Apps Environment resource ID (provide this to Azure support for GPU quota)"
  value       = azurerm_container_app_environment.gpu.id
}

output "container_apps_environment_name" {
  description = "Container Apps Environment name"
  value       = azurerm_container_app_environment.gpu.name
}

output "location" {
  description = "Azure region"
  value       = azurerm_resource_group.gpu.location
}
