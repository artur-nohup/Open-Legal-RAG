#===============================================================================
# Main Terraform Configuration
# Production Environment
#===============================================================================

locals {
  environment = var.environment
  project     = var.project_name
  name_prefix = "${var.project_name}-${var.environment}"

  tags = {
    Environment = local.environment
    Project     = local.project
    ManagedBy   = "Terraform"
    Repository  = "REDACTED_repo"
    CostCenter  = "Production"
  }
}

#-------------------------------------------------------------------------------
# Resource Group
#-------------------------------------------------------------------------------
resource "azurerm_resource_group" "main" {
  name     = "rg-${local.name_prefix}"
  location = var.location
  tags     = local.tags
}

#-------------------------------------------------------------------------------
# Networking
#-------------------------------------------------------------------------------
module "networking" {
  source = "../../modules/networking"

  name                = "vnet-${local.name_prefix}"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location
  address_space       = var.vnet_address_space

  subnets = {
    private-endpoints = {
      address_prefixes = ["10.2.1.0/24"]
    }
    container-apps = {
      address_prefixes = ["10.2.2.0/23"]
      delegation = {
        name                       = "container-apps-delegation"
        service_delegation_name    = "Microsoft.App/environments"
        service_delegation_actions = ["Microsoft.Network/virtualNetworks/subnets/join/action"]
      }
    }
  }

  private_dns_zones = {
    search = "privatelink.search.windows.net"
    blob   = "privatelink.blob.core.windows.net"
  }

  tags = local.tags
}

#-------------------------------------------------------------------------------
# Storage Account
#-------------------------------------------------------------------------------
module "storage" {
  source = "../../modules/storage-account"

  name                = "st${replace(local.name_prefix, "-", "")}"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location

  # Production uses GRS for geo-redundancy
  replication_type = "GRS"

  documents_container_name         = "documents"
  create_enriched_container        = true
  create_knowledge_store_container = true

  # Strict network rules in production
  network_default_action    = "Deny"
  shared_access_key_enabled = false  # Force Azure AD auth
  allowed_subnet_ids        = [module.networking.subnet_ids["private-endpoints"]]

  enable_private_endpoint    = true
  private_endpoint_subnet_id = module.networking.subnet_ids["private-endpoints"]
  blob_private_dns_zone_id   = module.networking.private_dns_zone_ids["blob"]

  tags = local.tags
}

#-------------------------------------------------------------------------------
# Azure AI Search
#-------------------------------------------------------------------------------
module "ai_search" {
  source = "../../modules/ai-search"

  name                = "srch-${local.name_prefix}"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location

  sku             = var.search_sku
  replica_count   = var.search_replica_count   # 2+ for SLA
  partition_count = var.search_partition_count

  # Strict security in production
  public_network_access_enabled = false
  local_authentication_enabled  = false  # Azure AD only

  enable_private_endpoint    = true
  private_endpoint_subnet_id = module.networking.subnet_ids["private-endpoints"]
  private_dns_zone_id        = module.networking.private_dns_zone_ids["search"]

  tags = local.tags
}

#-------------------------------------------------------------------------------
# Role Assignments
#-------------------------------------------------------------------------------
resource "azurerm_role_assignment" "search_to_storage_blob" {
  scope                = module.storage.id
  role_definition_name = "Storage Blob Data Reader"
  principal_id         = module.ai_search.principal_id
}

resource "azurerm_role_assignment" "search_to_storage_contributor" {
  scope                = module.storage.id
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = module.ai_search.principal_id
}
