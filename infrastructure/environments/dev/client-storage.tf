#===============================================================================
# Client Data Storage Account
#
# CRITICAL: This manages an EXISTING storage account with client data.
# See infrastructure/modules/storage-account/client-storage/ for protections.
#
# Import command (run once before first apply):
#   terraform import module.client_storage.azurerm_storage_account.this \
#     /subscriptions/REDACTED-SUBSCRIPTION-ID/resourceGroups/REDACTED_rg/providers/Microsoft.Storage/storageAccounts/REDACTED_storage
#===============================================================================

#-------------------------------------------------------------------------------
# Data source for the existing resource group (not managed by Terraform)
#-------------------------------------------------------------------------------
data "azurerm_resource_group" "client_data" {
  name = "REDACTED_rg"
}

#-------------------------------------------------------------------------------
# Client Data Storage Account
#-------------------------------------------------------------------------------
module "client_storage" {
  source = "../../modules/storage-account/client-storage"

  name                = "REDACTED_storage"
  resource_group_name = data.azurerm_resource_group.client_data.name
  location            = "germanywestcentral"

  # Current settings from Azure (matched to avoid drift)
  account_tier                  = "Standard"
  replication_type              = "LRS"
  access_tier                   = "Hot"
  shared_access_key_enabled     = true
  large_file_share_enabled      = true
  public_network_access_enabled = true

  # Blob retention
  blob_soft_delete_days      = 7
  container_soft_delete_days = 7

  # Firewall rules
  network_default_action = "Deny"
  allowed_ip_ranges      = ["REDACTED-IP-RANGE/24", "REDACTED-IP", "REDACTED-IP"]

  virtual_network_subnet_ids = []
}

#-------------------------------------------------------------------------------
# Private Endpoint - Client Storage Blob
#
# This private endpoint enables any VNet-integrated service (Function Apps,
# Container Apps, etc.) to reach REDACTED_storage over the VNet backbone instead
# of the public internet.  The private DNS zone ensures automatic name
# resolution — no per-service configuration needed.
#-------------------------------------------------------------------------------
resource "azurerm_private_endpoint" "client_storage_blob" {
  name                = "pe-${module.client_storage.name}-blob"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  subnet_id           = module.networking.subnet_ids["private-endpoints"]

  private_service_connection {
    name                           = "psc-${module.client_storage.name}-blob"
    private_connection_resource_id = module.client_storage.id
    subresource_names              = ["blob"]
    is_manual_connection           = false
  }

  private_dns_zone_group {
    name                 = "default"
    private_dns_zone_ids = [module.networking.private_dns_zone_ids["blob"]]
  }

  tags = local.tags
}
