#===============================================================================
# Entra ID Authentication Module - Variables
#===============================================================================

variable "display_name" {
  description = "Display name for the App Registration (e.g. 'app-REDACTED-project-dev')"
  type        = string
}

variable "redirect_uris" {
  description = "List of redirect URIs for the App Registration (one per Container App)"
  type        = list(string)
}

variable "spa_redirect_uris" {
  description = "Redirect URIs for public client (SPA/PKCE) flows, e.g. Claude Desktop OAuth callback"
  type        = list(string)
  default     = []
}

variable "sign_in_audience" {
  description = "Sign-in audience: AzureADMyOrg, AzureADMultipleOrgs, or AzureADandPersonalMicrosoftAccount"
  type        = string
  default     = "AzureADMyOrg"
}

variable "require_assignment" {
  description = "Whether users must be explicitly assigned to the app to sign in"
  type        = bool
  default     = true
}

variable "assigned_users" {
  description = "Map of name -> Entra ID object ID for users allowed to access the app"
  type        = map(string)
  default     = {}
}

variable "assigned_groups" {
  description = "Map of name -> Entra ID object ID for groups allowed to access the app"
  type        = map(string)
  default     = {}
}

variable "additional_owners" {
  description = "Extra Entra ID object IDs to add as owners of the App Registration"
  type        = list(string)
  default     = []
}

variable "client_secret_expiry" {
  description = "Relative expiry duration for the client secret (default: 2 years)"
  type        = string
  default     = "17520h"
}

variable "tags" {
  description = "Tags to apply as feature_tags on the App Registration"
  type        = map(string)
  default     = {}
}
