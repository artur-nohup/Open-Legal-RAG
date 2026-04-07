#===============================================================================
# Terraform Backend Configuration
# Staging Environment
#===============================================================================

terraform {
  backend "azurerm" {
    resource_group_name  = "rg-REDACTED-tfstate"
    storage_account_name = "stREDACTEDtfstate"  # Update after bootstrap
    container_name       = "tfstate"
    key                  = "staging/terraform.tfstate"
    use_oidc             = true
  }
}
