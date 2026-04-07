#===============================================================================
# Terraform Outputs
# Production Environment
#===============================================================================

output "resource_group_name" {
  value = azurerm_resource_group.main.name
}

output "resource_group_id" {
  value = azurerm_resource_group.main.id
}

output "vnet_id" {
  value = module.networking.vnet_id
}

output "subnet_ids" {
  value = module.networking.subnet_ids
}

output "storage_account_name" {
  value = module.storage.name
}

output "storage_account_id" {
  value = module.storage.id
}

output "storage_primary_blob_endpoint" {
  value = module.storage.primary_blob_endpoint
}

output "search_service_name" {
  value = module.ai_search.name
}

output "search_service_id" {
  value = module.ai_search.id
}

output "search_endpoint" {
  value = module.ai_search.endpoint
}
