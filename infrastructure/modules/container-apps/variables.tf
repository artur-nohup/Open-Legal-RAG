#===============================================================================
# Container Apps Module - Variables
#===============================================================================

variable "resource_group_name" {
  description = "Name of the resource group"
  type        = string
}

variable "location" {
  description = "Azure region"
  type        = string
}

variable "environment_name" {
  description = "Name of the Container Apps environment"
  type        = string
}

#-------------------------------------------------------------------------------
# Networking
#-------------------------------------------------------------------------------

variable "infrastructure_subnet_id" {
  description = "Subnet ID for Container Apps environment (for VNet integration)"
  type        = string
  default     = null
}

variable "zone_redundancy_enabled" {
  description = "Enable zone redundancy for the environment"
  type        = bool
  default     = false
}

#-------------------------------------------------------------------------------
# Log Analytics
#-------------------------------------------------------------------------------

variable "create_log_analytics" {
  description = "Whether to create a new Log Analytics workspace"
  type        = bool
  default     = true
}

variable "log_analytics_name" {
  description = "Name of the Log Analytics workspace (if creating)"
  type        = string
  default     = null
}

variable "log_analytics_workspace_id" {
  description = "Existing Log Analytics workspace ID (if not creating)"
  type        = string
  default     = null
}

variable "logs_destination" {
  description = "Container Apps environment log destination: log-analytics, azure-monitor, or empty string to disable logs"
  type        = string
  default     = "log-analytics"

  validation {
    condition     = contains(["log-analytics", "azure-monitor", ""], var.logs_destination)
    error_message = "logs_destination must be one of: log-analytics, azure-monitor, or empty string (disable logs)."
  }
}

variable "log_retention_days" {
  description = "Log retention in days"
  type        = number
  default     = 30
}

#-------------------------------------------------------------------------------
# Environment Storage
#-------------------------------------------------------------------------------

variable "environment_storages" {
  description = "Map of Azure File Share bindings for the Container Apps Environment"
  type = map(object({
    account_name = string
    share_name   = string
    access_key   = string
    access_mode  = optional(string, "ReadWrite")
  }))
  default = {}
}

#-------------------------------------------------------------------------------
# Container Apps Configuration
#-------------------------------------------------------------------------------

variable "container_apps" {
  description = "Map of container apps to create"
  type = map(object({
    image            = string
    cpu              = optional(number, 0.5)
    memory           = optional(string, "1Gi")
    min_replicas     = optional(number, 0)
    max_replicas     = optional(number, 10)
    revision_mode    = optional(string, "Single")
    env              = optional(map(string), {})
    secret_env       = optional(map(string), {})
    secrets          = optional(map(string), {})
    keyvault_secrets = optional(map(string), {})
    ingress = optional(object({
      external_enabled = optional(bool, true)
      target_port      = number
      transport        = optional(string, "auto")
      ip_restrictions = optional(list(object({
        name             = string
        ip_address_range = string
        action           = optional(string, "Allow")
        description      = optional(string, "")
      })), [])
    }))
    http_scale_rule = optional(object({
      name                = string
      concurrent_requests = number
    }))
    volumes = optional(list(object({
      name         = string
      storage_name = string
      storage_type = optional(string, "AzureFile")
    })), [])
    volume_mounts = optional(list(object({
      name = string
      path = string
    })), [])
    registries = optional(list(object({
      server   = string
      identity = optional(string, "System")
    })), [])
    sidecars = optional(list(object({
      name   = string
      image  = string
      cpu    = number
      memory = string
      env    = optional(map(string), {})
    })), [])
    custom_scale_rule = optional(object({
      name             = string
      custom_rule_type = string
      metadata         = map(string)
      authentication = optional(list(object({
        secret_name       = string
        trigger_parameter = string
      })), [])
    }))
    startup_probe = optional(object({
      transport               = optional(string, "TCP")
      port                    = number
      initial_delay           = optional(number, 5)
      interval_seconds        = optional(number, 5)
      failure_count_threshold = optional(number, 12)
      timeout                 = optional(number, 2)
    }))
  }))
  default = {}
}

#-------------------------------------------------------------------------------
# Tags
#-------------------------------------------------------------------------------

variable "tags" {
  description = "Tags to apply to resources"
  type        = map(string)
  default     = {}
}
