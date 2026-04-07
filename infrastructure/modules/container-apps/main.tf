#===============================================================================
# Container Apps Module
# Provisions Azure Container Apps environment and apps for web/chunking services
#===============================================================================

#-------------------------------------------------------------------------------
# Log Analytics Workspace (required for Container Apps)
#-------------------------------------------------------------------------------
resource "azurerm_log_analytics_workspace" "this" {
  count               = var.create_log_analytics ? 1 : 0
  name                = var.log_analytics_name
  resource_group_name = var.resource_group_name
  location            = var.location
  sku                 = "PerGB2018"
  retention_in_days   = var.log_retention_days

  tags = var.tags
}

#-------------------------------------------------------------------------------
# Container Apps Environment
#-------------------------------------------------------------------------------
resource "azurerm_container_app_environment" "this" {
  name                       = var.environment_name
  resource_group_name        = var.resource_group_name
  location                   = var.location
  logs_destination           = var.logs_destination
  log_analytics_workspace_id = var.logs_destination == "log-analytics" ? (var.create_log_analytics ? azurerm_log_analytics_workspace.this[0].id : var.log_analytics_workspace_id) : null

  # VNet integration (optional - for private networking)
  infrastructure_subnet_id = var.infrastructure_subnet_id

  # Zone redundancy for production workloads
  zone_redundancy_enabled = var.zone_redundancy_enabled

  tags = var.tags

  # Protect the environment from accidental destruction.
  # - prevent_destroy: Terraform will error rather than destroy this resource,
  #   which would take down all container apps and change the FQDN.
  # - ignore_changes on infrastructure_resource_group_name: Azure auto-populates
  #   this field with a platform-managed RG name when VNet integration is enabled.
  #   Since it's not set in our config, Terraform sees a diff (state value -> null)
  #   and triggers a ForceNew destroy+recreate on every apply.
  # - ignore_changes on workload_profile: Azure injects a default "Consumption"
  #   profile; we don't manage workload profiles in this module.
  lifecycle {
    prevent_destroy = true
    ignore_changes = [
      infrastructure_resource_group_name,
      workload_profile,
    ]
  }
}

#-------------------------------------------------------------------------------
# Container Apps Environment Storage
#-------------------------------------------------------------------------------
resource "azurerm_container_app_environment_storage" "storages" {
  for_each                     = var.environment_storages
  name                         = each.key
  container_app_environment_id = azurerm_container_app_environment.this.id
  account_name                 = each.value.account_name
  share_name                   = each.value.share_name
  access_key                   = each.value.access_key
  access_mode                  = each.value.access_mode
}

#-------------------------------------------------------------------------------
# Container Apps
#-------------------------------------------------------------------------------
resource "azurerm_container_app" "apps" {
  for_each = var.container_apps

  name                         = each.key
  resource_group_name          = var.resource_group_name
  container_app_environment_id = azurerm_container_app_environment.this.id
  revision_mode                = lookup(each.value, "revision_mode", "Single")

  identity {
    type = "SystemAssigned"
  }

  # Registry configuration (for pulling from private registries like ACR)
  dynamic "registry" {
    for_each = lookup(each.value, "registries", [])
    content {
      server   = registry.value.server
      identity = lookup(registry.value, "identity", "System")
    }
  }

  template {
    min_replicas = lookup(each.value, "min_replicas", 0)
    max_replicas = lookup(each.value, "max_replicas", 10)

    container {
      name   = each.key
      image  = each.value.image
      cpu    = lookup(each.value, "cpu", 0.5)
      memory = lookup(each.value, "memory", "1Gi")

      dynamic "env" {
        for_each = lookup(each.value, "env", {})
        content {
          name  = env.key
          value = env.value
        }
      }

      dynamic "env" {
        for_each = lookup(each.value, "secret_env", {})
        content {
          name        = env.key
          secret_name = env.value
        }
      }

      dynamic "volume_mounts" {
        for_each = lookup(each.value, "volume_mounts", [])
        content {
          name = volume_mounts.value.name
          path = volume_mounts.value.path
        }
      }

      dynamic "startup_probe" {
        for_each = lookup(each.value, "startup_probe", null) != null ? [each.value.startup_probe] : []
        content {
          transport               = startup_probe.value.transport
          port                    = startup_probe.value.port
          initial_delay           = startup_probe.value.initial_delay
          interval_seconds        = startup_probe.value.interval_seconds
          failure_count_threshold = startup_probe.value.failure_count_threshold
          timeout                 = startup_probe.value.timeout
        }
      }
    }

    # Sidecar containers (e.g. Tika for text extraction)
    dynamic "container" {
      for_each = lookup(each.value, "sidecars", [])
      content {
        name   = container.value.name
        image  = container.value.image
        cpu    = container.value.cpu
        memory = container.value.memory

        dynamic "env" {
          for_each = lookup(container.value, "env", {})
          content {
            name  = env.key
            value = env.value
          }
        }
      }
    }

    dynamic "volume" {
      for_each = lookup(each.value, "volumes", [])
      content {
        name         = volume.value.name
        storage_name = volume.value.storage_name
        storage_type = volume.value.storage_type
      }
    }

    dynamic "http_scale_rule" {
      for_each = lookup(each.value, "http_scale_rule", null) != null ? [each.value.http_scale_rule] : []
      content {
        name                = http_scale_rule.value.name
        concurrent_requests = http_scale_rule.value.concurrent_requests
      }
    }

    dynamic "custom_scale_rule" {
      for_each = lookup(each.value, "custom_scale_rule", null) != null ? [each.value.custom_scale_rule] : []
      content {
        name             = custom_scale_rule.value.name
        custom_rule_type = custom_scale_rule.value.custom_rule_type
        metadata         = custom_scale_rule.value.metadata

        dynamic "authentication" {
          for_each = lookup(custom_scale_rule.value, "authentication", [])
          content {
            secret_name       = authentication.value.secret_name
            trigger_parameter = authentication.value.trigger_parameter
          }
        }
      }
    }
  }

  # Ingress configuration
  dynamic "ingress" {
    for_each = lookup(each.value, "ingress", null) != null ? [each.value.ingress] : []
    content {
      external_enabled = lookup(ingress.value, "external_enabled", true)
      target_port      = ingress.value.target_port
      transport        = lookup(ingress.value, "transport", "auto")

      traffic_weight {
        percentage      = 100
        latest_revision = true
      }

      dynamic "ip_security_restriction" {
        for_each = lookup(ingress.value, "ip_restrictions", [])
        content {
          name             = ip_security_restriction.value.name
          ip_address_range = ip_security_restriction.value.ip_address_range
          action           = lookup(ip_security_restriction.value, "action", "Allow")
          description      = lookup(ip_security_restriction.value, "description", "")
        }
      }
    }
  }

  # Direct secrets (value stored in Container App)
  dynamic "secret" {
    for_each = lookup(each.value, "secrets", {})
    content {
      name  = secret.key
      value = secret.value
    }
  }

  # Key Vault secret references (value fetched at runtime via managed identity)
  dynamic "secret" {
    for_each = lookup(each.value, "keyvault_secrets", {})
    content {
      name                = secret.key
      key_vault_secret_id = secret.value
      identity            = "System"
    }
  }

  # Image, registry, and IP restrictions are managed outside Terraform:
  # - Image + registry: managed by CI/CD deploy workflow
  # - IP restrictions: managed via Azure CLI (Terraform-set restrictions
  #   don't work reliably on freshly created Container Apps)
  lifecycle {
    ignore_changes = [
      template[0].container[0].image,
      registry,
      ingress[0].ip_security_restriction,
    ]
  }

  tags = var.tags

  depends_on = [azurerm_container_app_environment_storage.storages]
}
