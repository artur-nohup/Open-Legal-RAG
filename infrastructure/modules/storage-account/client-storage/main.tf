#===============================================================================
# Client Data Storage Account Module (Imported)
#
# CRITICAL: This module manages an EXISTING storage account containing client
# data. It is imported into Terraform state, NOT created by Terraform.
#
# Protections:
#   - lifecycle { prevent_destroy = true } prevents Terraform from destroying it
#   - Blob/container soft delete enables recovery of accidentally deleted data
#   - CODEOWNERS requires explicit review for changes to this module
#===============================================================================

#-------------------------------------------------------------------------------
# Client Data Storage Account
#-------------------------------------------------------------------------------
resource "azurerm_storage_account" "this" {
  name                = var.name
  resource_group_name = var.resource_group_name
  location            = var.location

  account_tier             = var.account_tier
  account_replication_type = var.replication_type
  account_kind             = "StorageV2"
  access_tier              = var.access_tier

  min_tls_version                  = "TLS1_2"
  https_traffic_only_enabled       = true
  allow_nested_items_to_be_public  = false
  shared_access_key_enabled        = var.shared_access_key_enabled
  cross_tenant_replication_enabled = false
  large_file_share_enabled         = var.large_file_share_enabled
  public_network_access_enabled    = var.public_network_access_enabled

  blob_properties {
    container_delete_retention_policy {
      days = var.container_soft_delete_days
    }

    delete_retention_policy {
      days = var.blob_soft_delete_days
    }
  }

  network_rules {
    default_action = var.network_default_action
    ip_rules       = var.allowed_ip_ranges
    bypass         = ["AzureServices"]

    virtual_network_subnet_ids = var.virtual_network_subnet_ids
  }

  tags = var.tags

  lifecycle {
    prevent_destroy = true
  }
}

