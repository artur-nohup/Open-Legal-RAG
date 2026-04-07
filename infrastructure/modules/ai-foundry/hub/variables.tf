#===============================================================================
# AI Foundry Hub Module - Variables
#===============================================================================

variable "name" {
  description = "Name of the AI Foundry Hub"
  type        = string
}

variable "resource_group_name" {
  description = "Name of the resource group"
  type        = string
}

variable "location" {
  description = "Azure region"
  type        = string
}

variable "friendly_name" {
  description = "Display name for the AI Foundry Hub"
  type        = string
  default     = null
}

#-------------------------------------------------------------------------------
# Key Vault
#-------------------------------------------------------------------------------

variable "key_vault_name" {
  description = "Name of the Key Vault (must be globally unique, 3-24 chars, alphanumeric and hyphens)"
  type        = string

  validation {
    condition     = can(regex("^[a-zA-Z][a-zA-Z0-9-]{1,22}[a-zA-Z0-9]$", var.key_vault_name))
    error_message = "Key Vault name must be 3-24 characters, start with a letter, and contain only alphanumeric characters and hyphens."
  }
}

#-------------------------------------------------------------------------------
# Storage Account
#-------------------------------------------------------------------------------

variable "storage_account_name" {
  description = "Name of the storage account for AI Foundry Hub (alphanumeric, 3-24 chars)"
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9]{3,24}$", var.storage_account_name))
    error_message = "Storage account name must be 3-24 lowercase alphanumeric characters."
  }
}

#-------------------------------------------------------------------------------
# AI Foundry Project
#-------------------------------------------------------------------------------

variable "project_name" {
  description = "Name of the AI Foundry Project"
  type        = string
}

variable "project_friendly_name" {
  description = "Display name for the AI Foundry Project"
  type        = string
  default     = null
}

#-------------------------------------------------------------------------------
# Tags
#-------------------------------------------------------------------------------

variable "tags" {
  description = "Tags to apply to resources"
  type        = map(string)
  default     = {}
}
