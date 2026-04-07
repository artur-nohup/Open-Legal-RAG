#===============================================================================
# Terraform Variables
# Staging Environment
#===============================================================================

variable "subscription_id" {
  description = "Azure subscription ID"
  type        = string
  default     = "REDACTED-SUBSCRIPTION-ID"
}

variable "location" {
  description = "Azure region for all resources"
  type        = string
  default     = "westeurope"
}

variable "environment" {
  description = "Environment name"
  type        = string
  default     = "staging"
}

variable "project_name" {
  description = "Project name used for resource naming"
  type        = string
  default     = "REDACTED-project"
}

variable "search_sku" {
  description = "SKU for Azure AI Search"
  type        = string
  default     = "standard"
}

variable "search_replica_count" {
  description = "Number of search replicas"
  type        = number
  default     = 1
}

variable "search_partition_count" {
  description = "Number of search partitions"
  type        = number
  default     = 1
}

variable "enable_private_endpoints" {
  description = "Whether to enable private endpoints"
  type        = bool
  default     = true  # Enable in staging for production-like testing
}

variable "vnet_address_space" {
  description = "Address space for the virtual network"
  type        = list(string)
  default     = ["10.1.0.0/16"]
}

variable "container_apps_min_replicas" {
  description = "Minimum replicas for container apps"
  type        = number
  default     = 1  # Always running in staging
}

variable "container_apps_max_replicas" {
  description = "Maximum replicas for container apps"
  type        = number
  default     = 5
}
