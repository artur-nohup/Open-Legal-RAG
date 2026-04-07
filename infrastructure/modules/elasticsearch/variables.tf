#===============================================================================
# Elasticsearch Serverless Module - Variables
#===============================================================================

variable "name" {
  description = "Name of the Elasticsearch Serverless project"
  type        = string
}

variable "region_id" {
  description = "Elastic Cloud region (e.g. azure-westeurope, azure-germanywestcentral)"
  type        = string
}

#-------------------------------------------------------------------------------
# Search Lake Configuration
#-------------------------------------------------------------------------------

variable "search_power" {
  description = "Controls search performance on cached data (28-3000). Higher = more replicas, faster queries, higher cost."
  type        = number
  default     = 28

  validation {
    condition     = var.search_power >= 28 && var.search_power <= 3000
    error_message = "search_power must be between 28 and 3000."
  }
}

variable "boost_window" {
  description = "Days of recently ingested data to keep in fast cache (1-180)."
  type        = number
  default     = 7

  validation {
    condition     = var.boost_window >= 1 && var.boost_window <= 180
    error_message = "boost_window must be between 1 and 180."
  }
}

#-------------------------------------------------------------------------------
# Key Vault Integration
#-------------------------------------------------------------------------------

variable "key_vault_id" {
  description = "ID of the Key Vault to store Elasticsearch credentials in"
  type        = string
}
