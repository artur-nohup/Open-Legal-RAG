#===============================================================================
# Premium File Storage Module - Variables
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

variable "replication_type" {
  description = "Replication type (LRS or ZRS — Premium FileStorage only supports LRS and ZRS)"
  type        = string
  default     = "LRS"

  validation {
    condition     = contains(["LRS", "ZRS"], var.replication_type)
    error_message = "Premium FileStorage only supports LRS or ZRS replication."
  }
}

variable "shared_access_key_enabled" {
  description = "Whether shared access key authentication is enabled. Required for Container App file share mounts."
  type        = bool
  default     = false
}

variable "file_shares" {
  description = "Map of Azure File Shares to create. Key = share name. Quota is in GiB (minimum 32 for Premium)."
  type = map(object({
    quota       = number
    access_tier = optional(string, "Premium")
    protocol    = optional(string, "SMB")
  }))
  default = {}

  validation {
    condition     = alltrue([for s in values(var.file_shares) : s.quota >= 32])
    error_message = "Premium file share quota must be at least 32 GiB."
  }
}

variable "tags" {
  description = "Tags to apply to resources"
  type        = map(string)
  default     = {}
}
