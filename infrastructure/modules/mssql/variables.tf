#===============================================================================
# Azure SQL Database Module - Variables
#===============================================================================

#-------------------------------------------------------------------------------
# Required
#-------------------------------------------------------------------------------
variable "name" {
  description = "Name of the Azure SQL Server"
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

variable "administrator_password" {
  description = "Administrator password for the SQL Server"
  type        = string
  sensitive   = true
}

#-------------------------------------------------------------------------------
# Server Settings
#-------------------------------------------------------------------------------
variable "administrator_login" {
  description = "Administrator login name"
  type        = string
  default     = "REDACTED"
}

variable "sql_version" {
  description = "SQL Server version"
  type        = string
  default     = "12.0"
}

#-------------------------------------------------------------------------------
# Database Settings (Serverless defaults)
#-------------------------------------------------------------------------------
variable "sku_name" {
  description = "SKU name for the SQL Database (GP_S_Gen5_4 = serverless 4 vCores)"
  type        = string
  default     = "GP_S_Gen5_4"
}

variable "min_capacity" {
  description = "Minimum vCore capacity (serverless)"
  type        = number
  default     = 0.5
}

variable "auto_pause_delay_in_minutes" {
  description = "Minutes of inactivity before auto-pause (-1 to disable)"
  type        = number
  default     = 15

  validation {
    condition     = var.auto_pause_delay_in_minutes == -1 || (var.auto_pause_delay_in_minutes >= 15 && var.auto_pause_delay_in_minutes <= 10080)
    error_message = "auto_pause_delay_in_minutes must be -1 or between 15 and 10080 minutes."
  }
}

variable "max_size_gb" {
  description = "Maximum database size in GB"
  type        = number
  default     = 32
}

variable "backup_retention_days" {
  description = "Number of days to retain short-term (PITR) backups. Minimum 1, maximum 35."
  type        = number
  default     = 1

  validation {
    condition     = var.backup_retention_days >= 1 && var.backup_retention_days <= 35
    error_message = "backup_retention_days must be between 1 and 35."
  }
}

variable "diff_backup_interval_hours" {
  description = "Hours between differential backups. Valid values: 12 or 24."
  type        = number
  default     = 24

  validation {
    condition     = contains([12, 24], var.diff_backup_interval_hours)
    error_message = "diff_backup_interval_hours must be 12 or 24."
  }
}

variable "backup_storage_redundancy" {
  description = "Backup storage redundancy for SQL databases. Valid values: Geo, GeoZone, Local, Zone."
  type        = string
  default     = "Local"

  validation {
    condition     = contains(["Geo", "GeoZone", "Local", "Zone"], var.backup_storage_redundancy)
    error_message = "backup_storage_redundancy must be one of: Geo, GeoZone, Local, Zone."
  }
}

#-------------------------------------------------------------------------------
# Entra ID (Azure AD) Admin
#-------------------------------------------------------------------------------
variable "entra_admin_object_id" {
  description = "Object ID of the Entra ID admin for the SQL server. Empty string to disable."
  type        = string
  default     = ""
}

variable "entra_admin_display_name" {
  description = "Display name of the Entra ID admin."
  type        = string
  default     = ""
}

#-------------------------------------------------------------------------------
# Databases
#-------------------------------------------------------------------------------
variable "databases" {
  description = "Map of databases to create. Key = db name, value = {collation}"
  type        = map(map(string))
  default     = {}
}

#-------------------------------------------------------------------------------
# Firewall
#-------------------------------------------------------------------------------
variable "allow_azure_services" {
  description = "Allow access from Azure services (0.0.0.0 firewall rule)"
  type        = bool
  default     = false
}

variable "firewall_rules" {
  description = "List of custom firewall rules"
  type = list(object({
    name     = string
    start_ip = string
    end_ip   = string
  }))
  default = []
}

#-------------------------------------------------------------------------------
# Tags
#-------------------------------------------------------------------------------
variable "tags" {
  description = "Tags to apply to all resources"
  type        = map(string)
  default     = {}
}
