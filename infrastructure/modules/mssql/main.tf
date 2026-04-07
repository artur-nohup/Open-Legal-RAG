#===============================================================================
# Azure SQL Database Module (Serverless)
#===============================================================================

resource "azurerm_mssql_server" "this" {
  name                         = var.name
  resource_group_name          = var.resource_group_name
  location                     = var.location
  version                      = var.sql_version
  administrator_login          = var.administrator_login
  administrator_login_password = var.administrator_password
  minimum_tls_version          = "1.2"

  public_network_access_enabled = true

  identity {
    type = "SystemAssigned"
  }

  dynamic "azuread_administrator" {
    for_each = var.entra_admin_object_id != "" ? [1] : []
    content {
      login_username              = var.entra_admin_display_name
      object_id                   = var.entra_admin_object_id
      azuread_authentication_only = false
    }
  }

  tags = var.tags
}

#-------------------------------------------------------------------------------
# Databases
#-------------------------------------------------------------------------------
resource "azurerm_mssql_database" "databases" {
  for_each = var.databases

  name      = each.key
  server_id = azurerm_mssql_server.this.id

  sku_name                    = var.sku_name
  min_capacity                = var.min_capacity
  auto_pause_delay_in_minutes = var.auto_pause_delay_in_minutes
  max_size_gb                 = var.max_size_gb
  storage_account_type        = var.backup_storage_redundancy

  collation = lookup(each.value, "collation", "SQL_Latin1_General_CP1_CI_AS")

  short_term_retention_policy {
    retention_days           = var.backup_retention_days
    backup_interval_in_hours = var.diff_backup_interval_hours
  }

  tags = var.tags
}

#-------------------------------------------------------------------------------
# Firewall Rules
#-------------------------------------------------------------------------------
resource "azurerm_mssql_firewall_rule" "allow_azure_services" {
  count            = var.allow_azure_services ? 1 : 0
  name             = "AllowAzureServices"
  server_id        = azurerm_mssql_server.this.id
  start_ip_address = "0.0.0.0"
  end_ip_address   = "0.0.0.0"
}

resource "azurerm_mssql_firewall_rule" "custom" {
  for_each         = { for rule in var.firewall_rules : rule.name => rule }
  name             = each.value.name
  server_id        = azurerm_mssql_server.this.id
  start_ip_address = each.value.start_ip
  end_ip_address   = each.value.end_ip
}
