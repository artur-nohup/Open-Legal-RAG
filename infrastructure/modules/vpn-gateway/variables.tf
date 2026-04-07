#===============================================================================
# VPN Gateway VM Module - Variables
# WireGuard VPN gateway on a minimal Linux VM
#===============================================================================

variable "name" {
  description = "Base name for all resources (e.g. vpn-sync-REDACTED-project-dev)"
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

variable "subnet_id" {
  description = "Subnet ID to place the VM NIC in"
  type        = string
}

variable "vm_size" {
  description = "VM size (B2ats_v2: 2 vCPU / 1 GB, ~€7/mo in germanywestcentral)"
  type        = string
  default     = "Standard_B2ats_v2"
}

variable "admin_username" {
  description = "SSH admin username"
  type        = string
  default     = "azureuser"
}

variable "ssh_public_key" {
  description = "SSH public key for VM access"
  type        = string
}

#-------------------------------------------------------------------------------
# WireGuard Configuration
#-------------------------------------------------------------------------------

variable "wg_port" {
  description = "WireGuard listen port"
  type        = number
  default     = 51820
}

variable "wg_address" {
  description = "WireGuard tunnel interface address (e.g. 10.100.0.1/24)"
  type        = string
  default     = "10.100.0.1/24"
}

variable "remote_gateway_ip" {
  description = "Public IP of the remote (corporate) WireGuard peer. Leave empty to configure later."
  type        = string
  default     = ""
}

variable "remote_subnets" {
  description = "CIDR ranges of the remote (corporate) network behind the tunnel (e.g. [\"192.168.1.0/24\"]). Leave empty to configure later."
  type        = list(string)
  default     = []
}

variable "local_subnet" {
  description = "Azure subnet CIDR to expose through the tunnel (e.g. 10.0.1.0/24)"
  type        = string
  default     = "10.0.1.0/24"
}

variable "allowed_ssh_ips" {
  description = "IP CIDRs allowed to SSH into the VM (your IP)"
  type        = list(string)
  default     = []
}

variable "key_vault_name" {
  description = "Name of the Key Vault storing the ovpn-config secret"
  type        = string
}

variable "sentry_dsn" {
  description = "Sentry DSN for the sync-daemon services. Leave empty to disable Sentry."
  type        = string
  default     = ""
}

variable "sentry_environment" {
  description = "Sentry environment for the sync-daemon services."
  type        = string
  default     = "dev"
}

variable "sentry_traces_sample_rate" {
  description = "Sentry trace sample rate for the sync-daemon services."
  type        = string
  default     = "1.0"
}

variable "enable_openvpn" {
  description = "Enable OpenVPN auto-connect at boot (disable when using WireGuard site-to-site)"
  type        = bool
  default     = true
}

variable "remote_wg_public_key" {
  description = "WireGuard public key of the remote (corporate) peer. Leave empty to configure later."
  type        = string
  default     = ""
}

variable "private_ip_address" {
  description = "Static private IP address for the VM. Leave empty for dynamic allocation."
  type        = string
  default     = ""
}

variable "tags" {
  description = "Tags to apply to resources"
  type        = map(string)
  default     = {}
}
