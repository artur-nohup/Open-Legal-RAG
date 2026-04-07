#===============================================================================
# Terraform Outputs
# Development Environment
#===============================================================================

#-------------------------------------------------------------------------------
# Resource Group
#-------------------------------------------------------------------------------
output "resource_group_name" {
  description = "Name of the resource group"
  value       = azurerm_resource_group.main.name
}

output "resource_group_id" {
  description = "ID of the resource group"
  value       = azurerm_resource_group.main.id
}

#-------------------------------------------------------------------------------
# Networking
#-------------------------------------------------------------------------------
output "vnet_id" {
  description = "ID of the virtual network"
  value       = module.networking.vnet_id
}

output "subnet_ids" {
  description = "Map of subnet names to IDs"
  value       = module.networking.subnet_ids
}

#-------------------------------------------------------------------------------
# Pipeline Storage Account
#-------------------------------------------------------------------------------
output "pipeline_storage_account_name" {
  description = "Name of the pipeline storage account"
  value       = module.pipeline_storage.name
}

output "pipeline_storage_account_id" {
  description = "ID of the pipeline storage account"
  value       = module.pipeline_storage.id
}

#-------------------------------------------------------------------------------
# Azure AI Search
#-------------------------------------------------------------------------------
output "search_service_name" {
  description = "Name of the Azure AI Search service"
  value       = var.enable_ai_search ? module.ai_search[0].name : null
}

output "search_service_id" {
  description = "ID of the Azure AI Search service"
  value       = var.enable_ai_search ? module.ai_search[0].id : null
}

output "search_endpoint" {
  description = "Endpoint URL of the Azure AI Search service"
  value       = var.enable_ai_search ? module.ai_search[0].endpoint : null
}


#-------------------------------------------------------------------------------
# Client Data Storage Account
#-------------------------------------------------------------------------------
output "client_storage_account_name" {
  description = "Name of the client data storage account"
  value       = module.client_storage.name
}

output "client_storage_account_id" {
  description = "ID of the client data storage account"
  value       = module.client_storage.id
}

#-------------------------------------------------------------------------------
# Container Registry
#-------------------------------------------------------------------------------
output "acr_name" {
  description = "Name of the container registry"
  value       = module.container_registry.name
}

output "acr_login_server" {
  description = "Login server URL of the container registry"
  value       = module.container_registry.login_server
}

#-------------------------------------------------------------------------------
# Container Apps
#-------------------------------------------------------------------------------
output "container_apps_environment_id" {
  description = "ID of the Container Apps environment"
  value       = module.container_apps.environment_id
}

output "container_app_fqdns" {
  description = "FQDNs of the container apps"
  value       = module.container_apps.container_app_fqdns
}

output "chunker_app_url" {
  description = "URL of the agentic chunker app"
  value       = "https://${module.container_apps.container_app_fqdns["agentic-chunker"]}"
}

output "search_interface_app_url" {
  description = "URL of the search interface app"
  value       = var.enable_search_interface ? "https://${module.container_apps.container_app_fqdns["search-interface"]}" : null
}

output "search_mcp_url" {
  description = "URL of the search MCP server"
  value       = var.enable_search_interface ? "https://${module.container_apps.container_app_fqdns["search-mcp"]}/mcp" : null
}

output "index_manager_app_url" {
  description = "URL of the index manager app"
  value       = var.enable_index_manager ? "https://${module.container_apps.container_app_fqdns["index-manager"]}" : null
}

#-------------------------------------------------------------------------------
# Azure SQL Database
#-------------------------------------------------------------------------------
output "mssql_server_fqdn" {
  description = "FQDN of the Azure SQL Server"
  value       = var.enable_mssql ? module.mssql[0].fqdn : null
}

output "mssql_database_name" {
  description = "Name of the primary SQL database"
  value       = var.enable_mssql ? "datamanager" : null
}

#-------------------------------------------------------------------------------
# Pipeline Bridge Function App
#-------------------------------------------------------------------------------
output "pipeline_bridge_function_name" {
  description = "Name of the pipeline bridge function app"
  value       = var.enable_function_app ? module.pipeline_bridge[0].name : null
}

output "pipeline_bridge_hostname" {
  description = "Default hostname of the pipeline bridge function app"
  value       = var.enable_function_app ? module.pipeline_bridge[0].default_hostname : null
}

#-------------------------------------------------------------------------------
# AI Foundry
#-------------------------------------------------------------------------------
output "ai_foundry_hub_id" {
  description = "ID of the AI Foundry Hub"
  value       = var.enable_ai_foundry ? module.ai_foundry_hub[0].id : null
}

output "ai_foundry_project_id" {
  description = "ID of the AI Foundry Project"
  value       = var.enable_ai_foundry ? module.ai_foundry_hub[0].project_id : null
}

#-------------------------------------------------------------------------------
# AI Services
#-------------------------------------------------------------------------------
output "ai_services_name" {
  description = "Name of the AI Services account"
  value       = var.enable_ai_foundry ? module.ai_services[0].name : null
}

output "ai_services_endpoint" {
  description = "Endpoint URL of the AI Services account"
  value       = var.enable_ai_foundry ? module.ai_services[0].endpoint : null
}

#-------------------------------------------------------------------------------
# Elasticsearch Serverless
#-------------------------------------------------------------------------------
output "elasticsearch_url" {
  description = "Elasticsearch endpoint URL"
  value       = local.elasticsearch_ready ? module.elasticsearch[0].elasticsearch_url : null
  sensitive   = true
}

output "kibana_url" {
  description = "Kibana endpoint URL"
  value       = local.elasticsearch_ready ? module.elasticsearch[0].kibana_url : null
  sensitive   = true
}

#-------------------------------------------------------------------------------
# VPN Gateway VM
#-------------------------------------------------------------------------------
output "vpn_gateway_public_ip" {
  description = "Public IP of the VPN gateway VM — give this to the corporate IT admin"
  value       = var.enable_vpn_gateway && var.vpn_ssh_public_key != "" ? module.vpn_gateway[0].public_ip : null
}

output "vpn_gateway_ssh_command" {
  description = "SSH command to connect to the VPN gateway VM"
  value       = var.enable_vpn_gateway && var.vpn_ssh_public_key != "" ? module.vpn_gateway[0].ssh_command : null
}

output "vpn_gateway_configure_command" {
  description = "Command to run on the VM to configure the tunnel"
  value       = var.enable_vpn_gateway && var.vpn_ssh_public_key != "" ? module.vpn_gateway[0].configure_command : null
}
