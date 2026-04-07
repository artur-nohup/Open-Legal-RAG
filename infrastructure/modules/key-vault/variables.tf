#===============================================================================
# Key Vault Module - Variables
#===============================================================================

variable "name" {
  description = "Name of the Key Vault (globally unique, 3-24 chars)"
  type        = string

  validation {
    condition     = can(regex("^[a-zA-Z][a-zA-Z0-9-]{1,22}[a-zA-Z0-9]$", var.name))
    error_message = "Key Vault name must be 3-24 characters, start with a letter, and contain only alphanumeric characters and hyphens."
  }
}

variable "resource_group_name" {
  description = "Name of the resource group"
  type        = string
}

variable "location" {
  description = "Azure region"
  type        = string
}

variable "soft_delete_retention_days" {
  description = "Days to retain soft-deleted items (7-90). Cannot be changed after creation."
  type        = number
  default     = 7
}

variable "purge_protection_enabled" {
  description = "Enable purge protection (cannot be disabled once enabled). Use false in dev."
  type        = bool
  default     = false
}

variable "public_network_access_enabled" {
  description = "Whether public network access is allowed"
  type        = bool
  default     = true
}

variable "network_acls" {
  description = "Network ACL configuration. Set to null to allow all traffic."
  type = object({
    bypass                     = optional(string, "AzureServices")
    default_action             = string
    ip_rules                   = optional(list(string))
    virtual_network_subnet_ids = optional(list(string))
  })
  default = null
}

variable "secrets_users" {
  description = "Map of name -> principal_id for identities that need read-only access to secrets (Key Vault Secrets User)"
  type        = map(string)
  default     = {}
}

variable "secrets_officers" {
  description = "Map of name -> principal_id for identities that need read/write access to secrets (Key Vault Secrets Officer)"
  type        = map(string)
  default     = {}
}

variable "secret_names" {
  description = "List of secret names to generate URIs for. Values are seeded externally via CLI, never through Terraform."
  type        = list(string)
  default     = []
}

variable "tags" {
  description = "Tags to apply to resources"
  type        = map(string)
  default     = {}
}
