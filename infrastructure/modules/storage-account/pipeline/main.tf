#===============================================================================
# Pipeline Storage Account Module
# Provisions a storage account with queues and file shares for the
# document-processing pipeline (extraction, chunking, etc.).
#===============================================================================

resource "azurerm_storage_account" "this" {
  name                            = var.name
  resource_group_name             = var.resource_group_name
  location                        = var.location
  account_tier                    = var.account_tier
  account_replication_type        = var.replication_type
  account_kind                    = "StorageV2"
  min_tls_version                 = "TLS1_2"
  allow_nested_items_to_be_public = false
  shared_access_key_enabled       = var.shared_access_key_enabled
  https_traffic_only_enabled      = true

  tags = var.tags
}

#-------------------------------------------------------------------------------
# Queues
#-------------------------------------------------------------------------------
resource "azurerm_storage_queue" "queues" {
  for_each             = toset(var.queue_names)
  name                 = each.value
  storage_account_name = azurerm_storage_account.this.name
}

#-------------------------------------------------------------------------------
# File Shares
#-------------------------------------------------------------------------------
resource "azurerm_storage_share" "shares" {
  for_each           = var.file_shares
  name               = each.key
  storage_account_id = azurerm_storage_account.this.id
  quota              = each.value.quota
  access_tier        = each.value.access_tier
}
