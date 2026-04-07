#===============================================================================
# Networking Module - Variables
#===============================================================================

variable "name" {
  description = "Name of the virtual network"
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

variable "address_space" {
  description = "Address space for the virtual network"
  type        = list(string)
  default     = ["10.0.0.0/16"]
}

variable "subnets" {
  description = "Map of subnet configurations"
  type = map(object({
    address_prefixes                  = list(string)
    private_endpoint_network_policies = optional(string, "Disabled")
    create_nsg                        = optional(bool, true)
    service_endpoints                 = optional(list(string), [])
    delegation = optional(object({
      name                       = string
      service_delegation_name    = string
      service_delegation_actions = list(string)
    }))
  }))
  default = {}
}

variable "private_dns_zones" {
  description = "Map of private DNS zones to create"
  type        = map(string)
  default = {
    search = "privatelink.search.windows.net"
    blob   = "privatelink.blob.core.windows.net"
  }
}

variable "tags" {
  description = "Tags to apply to resources"
  type        = map(string)
  default     = {}
}
