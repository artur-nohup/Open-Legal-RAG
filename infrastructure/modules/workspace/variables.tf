#===============================================================================
# Workspace Module - Variables
#===============================================================================

variable "resource_group_name" {
  description = "Name of the resource group"
  type        = string
}

variable "location" {
  description = "Azure region for all resources"
  type        = string
}

variable "storage_account_name" {
  description = "Name of the workspace storage account (must be globally unique, 3-24 lowercase alphanumeric)"
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9]{3,24}$", var.storage_account_name))
    error_message = "Storage account name must be 3-24 characters, lowercase letters and numbers only."
  }
}

variable "container_app_environment_id" {
  description = "ID of the Container Apps Environment to deploy into"
  type        = string
}

variable "container_app_environment_default_domain" {
  description = "Default domain of the Container Apps Environment (for constructing internal URLs)"
  type        = string
}

variable "key_vault_id" {
  description = "ID of the Key Vault for RBAC assignments"
  type        = string
}

variable "key_vault_secret_uri_admin_token" {
  description = "Versionless Key Vault secret URI for the ws-admin-token secret"
  type        = string
}

variable "acr_id" {
  description = "ID of the Azure Container Registry for RBAC assignments"
  type        = string
}

variable "acr_login_server" {
  description = "Login server URL of the Azure Container Registry"
  type        = string
}

variable "ai_services_account_id" {
  description = "Resource ID of the Azure AI Services account (for Cognitive Services RBAC). Empty string skips the role assignment."
  type        = string
  default     = ""
}

variable "ai_services_endpoint" {
  description = "Endpoint URL of the Azure AI Services account (e.g. https://REDACTED.openai.azure.com). Empty string is safe — Go code falls back to a hardcoded default."
  type        = string
  default     = ""
}

variable "enable_entra_auth" {
  description = "Whether to create an Entra ID App Registration for workspace auth (requires azuread provider and sufficient Entra ID permissions)"
  type        = bool
  default     = false
}

variable "sentry_dsn" {
  description = "Sentry DSN for error tracking (public, not a secret). Empty string disables Sentry."
  type        = string
  default     = ""
}

variable "sentry_environment" {
  description = "Sentry environment tag (e.g. dev, staging, prod)"
  type        = string
  default     = "dev"
}

variable "tags" {
  description = "Tags to apply to resources"
  type        = map(string)
  default     = {}
}
