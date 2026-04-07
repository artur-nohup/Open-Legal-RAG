#===============================================================================
# Terraform Backend Configuration
# Development Environment
#
# Note: Update storage account name after running bootstrap script
#===============================================================================

terraform {
  backend "azurerm" {
    resource_group_name  = "rg-REDACTED-tfstate"
    storage_account_name = "stREDACTEDtfstate"
    container_name       = "tfstate"
    key                  = "dev/terraform.tfstate"
    use_oidc             = true
  }
}
