#===============================================================================
# Pipeline Storage Module - Variables
#===============================================================================

variable "name" {
  description = "Name of the storage account (must be globally unique, 3-24 lowercase alphanumeric)"
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9]{3,24}$", var.name))
    error_message = "Storage account name must be 3-24 characters, lowercase letters and numbers only."
  }
}

variable "resource_group_name" {
  description = "Name of the resource group"
  type        = string
}

variable "location" {
  description = "Azure region for the storage account"
  type        = string
}

variable "account_tier" {
  description = "Performance tier (Standard or Premium)"
  type        = string
  default     = "Standard"
}

variable "replication_type" {
  description = "Replication type (LRS, GRS, etc.)"
  type        = string
  default     = "LRS"
}

variable "shared_access_key_enabled" {
  description = "Whether shared access key authentication is enabled. Required for Container App file share mounts."
  type        = bool
  default     = false
}

variable "queue_names" {
  description = "List of queue names to create"
  type        = list(string)
  default     = []
}

variable "file_shares" {
  description = "Map of Azure File Shares to create. Key = share name."
  type = map(object({
    quota       = number
    access_tier = optional(string, "TransactionOptimized")
  }))
  default = {}
}

variable "tags" {
  description = "Tags to apply to resources"
  type        = map(string)
  default     = {}
}
