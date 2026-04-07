#===============================================================================
# Premium File Storage Module
# Provisions a Premium FileStorage account with provisioned Azure File shares.
# Premium = SSD-backed, billed per provisioned GiB (minimum 32 GiB per share).
#===============================================================================

resource "azurerm_storage_account" "this" {
  name                            = var.name
  resource_group_name             = var.resource_group_name
  location                        = var.location
  account_tier                    = "Premium"
  account_replication_type        = var.replication_type
  account_kind                    = "FileStorage"
  min_tls_version                 = "TLS1_2"
  allow_nested_items_to_be_public = false
  shared_access_key_enabled       = var.shared_access_key_enabled
  https_traffic_only_enabled      = true

  tags = var.tags
}

#-------------------------------------------------------------------------------
# File Shares (provisioned capacity — minimum 32 GiB each)
#-------------------------------------------------------------------------------
resource "azurerm_storage_share" "shares" {
  for_each           = var.file_shares
  name               = each.key
  storage_account_id = azurerm_storage_account.this.id
  quota              = each.value.quota
  access_tier        = each.value.access_tier
  enabled_protocol   = each.value.protocol
}
