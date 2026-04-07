#===============================================================================
# Elasticsearch Serverless Module
# Provisions an Elastic Cloud Serverless project and stores its credentials
# in Key Vault so downstream services (indexing worker) can consume them
# without manual secret seeding.
#===============================================================================

terraform {
  required_providers {
    ec = {
      source  = "elastic/ec"
      version = "~> 0.12"
    }
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 4.0"
    }
  }
}

resource "ec_elasticsearch_project" "this" {
  name      = var.name
  region_id = var.region_id

  search_lake = {
    search_power = var.search_power
    boost_window = var.boost_window
  }
}

#-------------------------------------------------------------------------------
# Store credentials in Key Vault
#
# This is an exception to the "never store secrets via Terraform" convention:
# the Elasticsearch Serverless project is fully Terraform-managed, so its
# computed credentials exist in state regardless. Writing them to Key Vault
# here avoids a manual seeding step and keeps the deployment self-contained.
#-------------------------------------------------------------------------------
resource "azurerm_key_vault_secret" "elasticsearch_url" {
  name         = "elasticsearch-url"
  value        = ec_elasticsearch_project.this.endpoints.elasticsearch
  key_vault_id = var.key_vault_id
}

resource "azurerm_key_vault_secret" "elasticsearch_username" {
  name         = "elasticsearch-username"
  value        = ec_elasticsearch_project.this.credentials.username
  key_vault_id = var.key_vault_id
}

resource "azurerm_key_vault_secret" "elasticsearch_password" {
  name         = "elasticsearch-password"
  value        = ec_elasticsearch_project.this.credentials.password
  key_vault_id = var.key_vault_id
}
