
#===============================================================================
# Terraform Variables
# Development Environment
#===============================================================================

#-------------------------------------------------------------------------------
# Global Settings
#-------------------------------------------------------------------------------

variable "subscription_id" {
  description = "Azure subscription ID"
  type        = string
  default     = "REDACTED-SUBSCRIPTION-ID"
}

variable "location" {
  description = "Azure region for all resources"
  type        = string
  default     = "germanywestcentral"
}

variable "environment" {
  description = "Environment name"
  type        = string
  default     = "dev"
}

variable "project_name" {
  description = "Project name used for resource naming"
  type        = string
  default     = "REDACTED-project"
}

#-------------------------------------------------------------------------------
# AI Search Settings
#-------------------------------------------------------------------------------

variable "enable_ai_search" {
  description = "Whether to deploy Azure AI Search (set to false to save costs when not needed)"
  type        = bool
  default     = true
}

variable "search_sku" {
  description = "SKU for Azure AI Search"
  type        = string
  default     = "basic"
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

variable "chunking_mode" {
  description = "Chunking mode for the agentic chunker: 'fixed' (no LLM cost) or 'llm' (agentic chunking)"
  type        = string
  default     = "fixed"

  validation {
    condition     = contains(["fixed", "llm"], var.chunking_mode)
    error_message = "chunking_mode must be 'fixed' or 'llm'."
  }
}

#-------------------------------------------------------------------------------
# Networking Settings
#-------------------------------------------------------------------------------

variable "enable_private_endpoints" {
  description = "Whether to enable private endpoints for services"
  type        = bool
  default     = false # Set to false for dev to simplify access
}

variable "allowed_ip_ranges" {
  description = "IP addresses allowed to access services through the firewall (for local dev access)"
  type        = list(string)
  default     = []
}

variable "vnet_address_space" {
  description = "Address space for the virtual network"
  type        = list(string)
  default     = ["10.0.0.0/16"]
}

#-------------------------------------------------------------------------------
# Container Apps Settings
#-------------------------------------------------------------------------------

variable "container_apps_min_replicas" {
  description = "Minimum replicas for container apps"
  type        = number
  default     = 0 # Scale to zero in dev
}

variable "container_apps_max_replicas" {
  description = "Maximum replicas for container apps"
  type        = number
  default     = 3
}

variable "container_apps_logs_destination" {
  description = "Log destination for Container Apps environment: log-analytics, azure-monitor, or empty string to disable logs"
  type        = string
  default     = ""

  validation {
    condition     = contains(["log-analytics", "azure-monitor", ""], var.container_apps_logs_destination)
    error_message = "container_apps_logs_destination must be one of: log-analytics, azure-monitor, or empty string (disable logs)."
  }
}

variable "enable_search_interface" {
  description = "Whether to deploy the search interface container app"
  type        = bool
  default     = false
}

variable "search_interface_max_replicas" {
  description = "Maximum replicas for the search interface"
  type        = number
  default     = 1
}

variable "enable_index_manager" {
  description = "Whether to deploy the index manager container app"
  type        = bool
  default     = false
}

variable "index_manager_max_replicas" {
  description = "Maximum replicas for the index manager"
  type        = number
  default     = 1
}

variable "queue_workers" {
  description = "Number of concurrent LLM workers in the agentic chunker queue"
  type        = number
  default     = 3
}

variable "queue_max_size" {
  description = "Maximum number of queued items before returning 503"
  type        = number
  default     = 20
}

variable "queue_item_ttl" {
  description = "Per-item timeout in seconds (should be less than skillset 230s timeout)"
  type        = number
  default     = 200
}

variable "openai_api_key" {
  description = "DEPRECATED: Now managed in Key Vault. This variable is ignored but kept to avoid workflow warnings from TF_VAR_openai_api_key."
  type        = string
  sensitive   = true
  default     = ""
}

variable "enable_container_app_auth" {
  description = "Enable Entra ID authentication on container apps"
  type        = bool
  default     = false
}

variable "auth_assigned_users" {
  description = "Map of name -> Entra ID object ID for users allowed to access authenticated apps"
  type        = map(string)
  default     = {}
}

variable "auth_assigned_groups" {
  description = "Map of name -> Entra ID object ID for groups allowed to access authenticated apps"
  type        = map(string)
  default     = {}
}

variable "auth_app_configs" {
  description = "Per-app Entra ID auth configuration. Keys must match container_apps names."
  type = map(object({
    excluded_paths         = optional(list(string), ["/health"])
    unauthenticated_action = optional(string, "RedirectToLoginPage")
  }))
  default = {}
}

variable "container_apps_allowed_ips" {
  description = "List of IP addresses (CIDR) allowed to access Container Apps ingress"
  type        = list(string)
  default     = []
}

#-------------------------------------------------------------------------------
# Azure SQL Database Settings
#-------------------------------------------------------------------------------

variable "enable_mssql" {
  description = "Whether to deploy Azure SQL Database (serverless)"
  type        = bool
  default     = true
}

variable "enable_function_app" {
  description = "Whether to deploy the pipeline-bridge Function App (Flex Consumption)"
  type        = bool
  default     = false
}

variable "mssql_admin_password" {
  description = "Administrator password for the Azure SQL Server"
  type        = string
  sensitive   = true
  default     = ""
}

#-------------------------------------------------------------------------------
# AI Foundry Settings
#-------------------------------------------------------------------------------

variable "enable_ai_foundry" {
  description = "Whether to deploy AI Foundry Hub, AI Services, and model deployments"
  type        = bool
  default     = false
}

variable "openai_model_deployments" {
  description = "Map of OpenAI model deployments to create on the AI Services account"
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
# Text Extraction Pipeline Settings
#-------------------------------------------------------------------------------

variable "enable_extraction_pipeline" {
  description = "Whether to deploy the text extraction pipeline (storage, queue, worker)"
  type        = bool
  default     = true
}

variable "extraction_max_replicas" {
  description = "Maximum replicas for the extraction worker (each uses ~2.5 vCPU)"
  type        = number
  default     = 20
}

variable "chunking_max_replicas" {
  description = "Maximum replicas for the chunking worker"
  type        = number
  default     = 1
}

variable "field_extraction_max_replicas" {
  description = "Maximum replicas for the field extraction worker"
  type        = number
  default     = 1
}

#-------------------------------------------------------------------------------
# Workspace System Settings
#-------------------------------------------------------------------------------

variable "enable_workspace" {
  description = "Whether to deploy the workspace system (orchestrator + worker jobs)"
  type        = bool
  default     = false
}

#-------------------------------------------------------------------------------
# Observability Settings
#-------------------------------------------------------------------------------

variable "enable_sentry" {
  description = "Enable Sentry error tracking, logs, and metrics ingestion. Set to false to stop all Sentry costs."
  type        = bool
  default     = false
}

variable "sentry_dsn" {
  description = "Sentry DSN for error tracking (public, not a secret). Only used when enable_sentry = true."
  type        = string
  default     = ""
}

variable "enable_function_app_app_insights" {
  description = "Whether to configure Function App to send telemetry to Application Insights"
  type        = bool
  default     = false
}

variable "enable_elasticsearch" {
  description = "Whether to deploy Elastic Cloud (Azure Marketplace monitor + Serverless project)"
  type        = bool
  default     = false
}

variable "elastic_cloud_api_key" {
  description = "Elastic Cloud API key from the Azure Marketplace-linked org (GitHub secret)"
  type        = string
  sensitive   = true
  default     = ""
}

#-------------------------------------------------------------------------------
# VPN Gateway VM Settings
#-------------------------------------------------------------------------------

variable "enable_vpn_gateway" {
  description = "Whether to deploy the WireGuard VPN gateway VM"
  type        = bool
  default     = false
}

variable "vpn_ssh_public_key" {
  description = "SSH public key for the VPN gateway VM"
  type        = string
  default     = "ssh-ed25519 REDACTED-SSH-PUBLIC-KEY REDACTED@REDACTED-host.local"
}

variable "vpn_remote_gateway_ip" {
  description = "Public IP of the corporate VPN endpoint (get from IT admin)"
  type        = string
  default     = ""
}

variable "vpn_remote_subnets" {
  description = "CIDR ranges of the corporate network behind the tunnel (get from IT admin)"
  type        = list(string)
  default     = []
}

variable "vpn_remote_wg_public_key" {
  description = "WireGuard public key of the corporate peer (get from IT admin)"
  type        = string
  default     = ""
}

variable "vpn_enable_openvpn" {
  description = "Enable OpenVPN auto-connect at boot (disable when using WireGuard site-to-site)"
  type        = bool
  default     = false
}
