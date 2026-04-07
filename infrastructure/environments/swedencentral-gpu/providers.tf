#===============================================================================
# Terraform Providers Configuration
# Sweden Central GPU Environment
#===============================================================================

terraform {
  required_version = ">= 1.8.0"

  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 4.0"
    }
  }
}

provider "azurerm" {
  features {
    resource_group {
      prevent_deletion_if_contains_resources = true
    }
  }

  use_oidc            = true
  subscription_id     = var.subscription_id
  storage_use_azuread = true
}
