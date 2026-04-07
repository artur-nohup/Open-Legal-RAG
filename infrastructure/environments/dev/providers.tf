#===============================================================================
# Terraform Providers Configuration
# Development Environment
#===============================================================================

terraform {
  required_version = ">= 1.8.0"

  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 4.0"
    }
    azapi = {
      source  = "azure/azapi"
      version = "~> 2.0"
    }
    azuread = {
      source  = "hashicorp/azuread"
      version = "~> 3.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
    ec = {
      source  = "elastic/ec"
      version = "~> 0.12"
    }
  }
}

# AzureRM provider with OIDC authentication
provider "azurerm" {
  features {
    resource_group {
      prevent_deletion_if_contains_resources = true
    }
    key_vault {
      purge_soft_delete_on_destroy = false
    }
  }

  # OIDC authentication - credentials provided via environment variables:
  # ARM_CLIENT_ID, ARM_TENANT_ID, ARM_SUBSCRIPTION_ID, ARM_USE_OIDC
  use_oidc            = true
  subscription_id     = var.subscription_id
  storage_use_azuread = true
}

# AzAPI provider for cutting-edge Azure features not yet in AzureRM
provider "azapi" {
  # Inherits authentication from environment
  use_oidc = true
}

# AzureAD provider for Entra ID resources
provider "azuread" {
  use_oidc = true
}

# Elastic Cloud provider for Elasticsearch Serverless
# The API key comes from the Azure Marketplace-linked Elastic Cloud org.
# Stored as GitHub secret ELASTIC_CLOUD_API_KEY, passed via TF_VAR_.
provider "ec" {
  apikey = var.elastic_cloud_api_key != "" ? var.elastic_cloud_api_key : "placeholder-not-used"
}
