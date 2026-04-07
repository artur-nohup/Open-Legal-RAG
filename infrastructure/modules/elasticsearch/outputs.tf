#===============================================================================
# Elasticsearch Serverless Module - Outputs
#===============================================================================

output "id" {
  description = "ID of the Elasticsearch Serverless project"
  value       = ec_elasticsearch_project.this.id
}

output "name" {
  description = "Name of the Elasticsearch Serverless project"
  value       = ec_elasticsearch_project.this.name
}

output "elasticsearch_url" {
  description = "Elasticsearch endpoint URL"
  value       = ec_elasticsearch_project.this.endpoints.elasticsearch
}

output "kibana_url" {
  description = "Kibana endpoint URL"
  value       = ec_elasticsearch_project.this.endpoints.kibana
}

output "cloud_id" {
  description = "Cloud ID for connecting Elastic agents and clients"
  value       = ec_elasticsearch_project.this.cloud_id
}

output "secret_uris" {
  description = "Map of Key Vault secret names to their versionless URIs (for Container App references)"
  value = {
    elasticsearch-url      = azurerm_key_vault_secret.elasticsearch_url.versionless_id
    elasticsearch-username = azurerm_key_vault_secret.elasticsearch_username.versionless_id
    elasticsearch-password = azurerm_key_vault_secret.elasticsearch_password.versionless_id
  }
}
