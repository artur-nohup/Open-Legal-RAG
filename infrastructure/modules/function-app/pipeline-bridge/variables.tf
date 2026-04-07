#===============================================================================
# Pipeline Bridge Function App - Variables
#===============================================================================

variable "name" {
  description = "Name of the Function App"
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

variable "service_plan_name" {
  description = "Name of the App Service Plan"
  type        = string
}

variable "storage_account_name" {
  description = "Name of the storage account for function runtime"
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9]{3,24}$", var.storage_account_name))
    error_message = "Storage account name must be 3-24 characters, lowercase letters and numbers only."
  }
}

variable "sql_connection_string" {
  description = "ADO.NET connection string to Azure SQL (for SQL trigger binding)"
  type        = string
  sensitive   = true
}

variable "virtual_network_subnet_id" {
  description = "Subnet ID for VNet integration (outbound traffic)"
  type        = string
  default     = null
}

variable "application_insights_connection_string" {
  description = "Application Insights connection string for monitoring"
  type        = string
  default     = null
}

variable "queue_account_name" {
  description = "Storage account name for all pipeline queues (queue names discovered from pipeline_steps table)"
  type        = string
  default     = ""
}

variable "sentry_dsn" {
  description = "Sentry DSN for error tracking"
  type        = string
  default     = ""
}

variable "sentry_environment" {
  description = "Sentry environment name (dev, staging, prod)"
  type        = string
  default     = ""
}

variable "tags" {
  description = "Tags to apply to resources"
  type        = map(string)
  default     = {}
}
