#===============================================================================
# Azure SQL Database Module - Outputs
#===============================================================================

output "server_id" {
  description = "ID of the Azure SQL Server"
  value       = azurerm_mssql_server.this.id
}

output "server_name" {
  description = "Name of the Azure SQL Server"
  value       = azurerm_mssql_server.this.name
}

output "fqdn" {
  description = "Fully qualified domain name of the SQL Server"
  value       = azurerm_mssql_server.this.fully_qualified_domain_name
}

output "port" {
  description = "SQL Server port"
  value       = 1433
}

output "administrator_login" {
  description = "Administrator login name"
  value       = azurerm_mssql_server.this.administrator_login
}

output "database_names" {
  description = "List of created database names"
  value       = [for db in azurerm_mssql_database.databases : db.name]
}

output "database_ids" {
  description = "Map of database names to IDs"
  value       = { for k, db in azurerm_mssql_database.databases : k => db.id }
}

output "principal_id" {
  description = "Principal ID of the SQL Server managed identity"
  value       = azurerm_mssql_server.this.identity[0].principal_id
}
