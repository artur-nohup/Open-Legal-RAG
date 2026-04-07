#===============================================================================
# Terraform Backend Configuration
# Sweden Central GPU Environment
#===============================================================================

terraform {
  backend "azurerm" {
    resource_group_name  = "rg-REDACTED-tfstate"
    storage_account_name = "stREDACTEDtfstate"
    container_name       = "tfstate"
    key                  = "swedencentral-gpu/terraform.tfstate"
    use_oidc             = true
  }
}
