#===============================================================================
# Client Storage Module - Variables
#===============================================================================

variable "name" {
  description = "Name of the storage account"
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9]{3,24}$", var.name))
    error_message = "Storage account name must be 3-24 lowercase alphanumeric characters."
  }
}

variable "resource_group_name" {
  description = "Name of the existing resource group"
  type        = string
}

variable "location" {
  description = "Azure region of the storage account"
  type        = string
}

variable "account_tier" {
  description = "Storage account tier"
  type        = string
  default     = "Standard"
}

variable "replication_type" {
  description = "Storage account replication type"
  type        = string
  default     = "LRS"
}

variable "access_tier" {
  description = "Blob access tier"
  type        = string
  default     = "Hot"
}

variable "shared_access_key_enabled" {
  description = "Whether shared access key authentication is enabled"
  type        = bool
  default     = true
}

variable "large_file_share_enabled" {
  description = "Whether large file shares are enabled"
  type        = bool
  default     = true
}

variable "public_network_access_enabled" {
  description = "Whether public network access is enabled"
  type        = bool
  default     = true
}

variable "blob_soft_delete_days" {
  description = "Number of days for blob soft delete retention"
  type        = number
  default     = 7
}

variable "container_soft_delete_days" {
  description = "Number of days for container soft delete retention"
  type        = number
  default     = 7
}

variable "network_default_action" {
  description = "Default action for network rules (Allow or Deny)"
  type        = string
  default     = "Deny"
}

variable "allowed_ip_ranges" {
  description = "List of IP addresses or CIDR ranges allowed through the firewall"
  type        = list(string)
  default     = []
}

variable "virtual_network_subnet_ids" {
  description = "List of subnet IDs allowed through the storage firewall"
  type        = list(string)
  default     = []
}

variable "tags" {
  description = "Tags to apply to the storage account"
  type        = map(string)
  default     = {}
}
