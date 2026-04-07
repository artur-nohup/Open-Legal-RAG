#===============================================================================
# AI Services Module - Variables
#===============================================================================

variable "name" {
  description = "Name of the AI Services account"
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

variable "sku_name" {
  description = "SKU for the AI Services account"
  type        = string
  default     = "S0"

  validation {
    condition     = contains(["F0", "F1", "S0", "S1", "S2", "S3", "S4", "S5", "S6", "P0", "P1", "P2", "E0"], var.sku_name)
    error_message = "Invalid SKU. Must be one of: F0, F1, S0, S1, S2, S3, S4, S5, S6, P0, P1, P2, E0."
  }
}

variable "custom_subdomain_name" {
  description = "Custom subdomain for Entra ID token-based authentication. Required for private endpoints and Azure OpenAI SDK usage."
  type        = string
}

variable "local_authentication_enabled" {
  description = "Whether API key authentication is enabled"
  type        = bool
  default     = true
}

variable "public_network_access" {
  description = "Whether public network access is allowed. Possible values: Enabled, Disabled."
  type        = string
  default     = "Enabled"

  validation {
    condition     = contains(["Enabled", "Disabled"], var.public_network_access)
    error_message = "public_network_access must be 'Enabled' or 'Disabled'."
  }
}

#-------------------------------------------------------------------------------
# Model Deployments
#-------------------------------------------------------------------------------

variable "model_deployments" {
  description = "Map of model deployments to create on the AI Services account"
  type = map(object({
    format                 = string
    model_name             = string
    model_version          = optional(string)
    sku_name               = optional(string, "Standard")
    sku_capacity           = optional(number, 1)
    version_upgrade_option = optional(string, "OnceNewDefaultVersionAvailable")
  }))
  default = {}
}

#-------------------------------------------------------------------------------
# Private Endpoint Configuration
#-------------------------------------------------------------------------------

variable "enable_private_endpoint" {
  description = "Whether to create a private endpoint for the AI Services account"
  type        = bool
  default     = false
}

variable "private_endpoint_subnet_id" {
  description = "Subnet ID for the private endpoint"
  type        = string
  default     = null
}

variable "private_dns_zone_id" {
  description = "Private DNS zone ID for AI Services (privatelink.cognitiveservices.azure.com)"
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
