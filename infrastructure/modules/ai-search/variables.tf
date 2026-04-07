#===============================================================================
# Azure AI Search Module - Variables
#===============================================================================

variable "name" {
  description = "Name of the Azure AI Search service"
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,58}[a-z0-9]$", var.name))
    error_message = "Name must be 2-60 characters, start with a letter, contain only lowercase letters, numbers, and hyphens."
  }
}

variable "resource_group_name" {
  description = "Name of the resource group"
  type        = string
}

variable "location" {
  description = "Azure region for the search service"
  type        = string
}

variable "sku" {
  description = "SKU tier for the search service"
  type        = string
  default     = "standard"

  validation {
    condition = contains([
      "free", "basic", "standard", "standard2",
      "standard3", "storage_optimized_l1", "storage_optimized_l2"
    ], var.sku)
    error_message = "Invalid SKU. Must be one of: free, basic, standard, standard2, standard3, storage_optimized_l1, storage_optimized_l2."
  }
}

variable "replica_count" {
  description = "Number of replicas (1-12). Need at least 2 for high availability with 99.9% SLA."
  type        = number
  default     = 1

  validation {
    condition     = var.replica_count >= 1 && var.replica_count <= 12
    error_message = "Replica count must be between 1 and 12."
  }
}

variable "partition_count" {
  description = "Number of partitions for index sharding. More partitions = more storage and throughput."
  type        = number
  default     = 1

  validation {
    condition     = contains([1, 2, 3, 4, 6, 12], var.partition_count)
    error_message = "Partition count must be one of: 1, 2, 3, 4, 6, 12."
  }
}

variable "public_network_access_enabled" {
  description = "Whether public network access is enabled. Set to false for private-only access."
  type        = bool
  default     = false
}

variable "local_authentication_enabled" {
  description = "Whether API key authentication is enabled. Set to false to require Azure AD auth."
  type        = bool
  default     = false
}

variable "semantic_search_sku" {
  description = "SKU for semantic search. 'free' for limited queries, 'standard' for production."
  type        = string
  default     = "free"

  validation {
    condition     = contains(["free", "standard"], var.semantic_search_sku)
    error_message = "Semantic search SKU must be 'free' or 'standard'."
  }
}

#-------------------------------------------------------------------------------
# Private Endpoint Configuration
#-------------------------------------------------------------------------------

variable "allowed_ips" {
  description = "List of IP addresses allowed to access the search service (for local dev access when public access is restricted)"
  type        = list(string)
  default     = []
}

variable "enable_private_endpoint" {
  description = "Whether to create a private endpoint for the search service"
  type        = bool
  default     = false
}

variable "private_endpoint_subnet_id" {
  description = "Subnet ID for the private endpoint"
  type        = string
  default     = null
}

variable "private_dns_zone_id" {
  description = "Private DNS zone ID for search service (privatelink.search.windows.net)"
  type        = string
  default     = null
}

#-------------------------------------------------------------------------------
# Monitoring
#-------------------------------------------------------------------------------

variable "log_analytics_workspace_id" {
  description = "Log Analytics workspace ID for diagnostic logs"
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
