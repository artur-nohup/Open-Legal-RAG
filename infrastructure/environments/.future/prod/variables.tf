#===============================================================================
# Terraform Variables
# Production Environment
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
  default     = "prod"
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
  description = "Number of search replicas (2+ for 99.9% SLA)"
  type        = number
  default     = 2
}

variable "search_partition_count" {
  description = "Number of search partitions"
  type        = number
  default     = 1
}

variable "enable_private_endpoints" {
  description = "Whether to enable private endpoints"
  type        = bool
  default     = true
}

variable "vnet_address_space" {
  description = "Address space for the virtual network"
  type        = list(string)
  default     = ["10.2.0.0/16"]
}

variable "container_apps_min_replicas" {
  description = "Minimum replicas for container apps"
  type        = number
  default     = 2  # High availability in prod
}

variable "container_apps_max_replicas" {
  description = "Maximum replicas for container apps"
  type        = number
  default     = 10
}

variable "container_apps_zone_redundancy" {
  description = "Enable zone redundancy for container apps"
  type        = bool
  default     = true
}
