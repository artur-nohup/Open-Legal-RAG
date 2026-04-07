#===============================================================================
# Variables
# Sweden Central GPU Environment
#===============================================================================

variable "subscription_id" {
  description = "Azure Subscription ID"
  type        = string
  default     = "REDACTED-SUBSCRIPTION-ID"
}

variable "location" {
  description = "Azure region"
  type        = string
  default     = "swedencentral"
}

variable "project_name" {
  description = "Project name used in resource naming"
  type        = string
  default     = "REDACTED-project"
}
