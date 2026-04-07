#===============================================================================
# Container App Authentication (Entra ID / Easy Auth)
# Conditional on var.enable_container_app_auth
#
# Uses a single shared App Registration for all Container Apps.
# Per-app configuration is driven by var.auth_app_configs.
#===============================================================================

# Keep required owners pinned so local/CI applies don't orphan the shared auth app.
locals {
  auth_app_required_owner_object_ids = toset([
    "REDACTED-OBJECT-ID-1", # Human break-glass owner
    "REDACTED-OBJECT-ID-2", # GitHub Actions OIDC SP
  ])
}

#-------------------------------------------------------------------------------
# Entra ID App Registration (shared across all Container Apps)
#-------------------------------------------------------------------------------
module "entra_auth" {
  count  = var.enable_container_app_auth ? 1 : 0
  source = "../../modules/entra-auth"

  display_name      = "app-${local.name_prefix}"
  additional_owners = tolist(local.auth_app_required_owner_object_ids)

  redirect_uris = concat(
    [for name, _ in var.auth_app_configs :
      "https://${name}.${module.container_apps.default_domain}/.auth/login/aad/callback"
    ],
    # OAuth proxy callback (Web platform — requires client_secret for token exchange)
    ["https://search-mcp.${module.container_apps.default_domain}/oauth/callback"],
  )

  # SPA (PKCE) redirect URIs for Claude Desktop direct OAuth
  spa_redirect_uris = [
    "https://claude.ai/api/mcp/auth_callback",
    "https://claude.com/api/mcp/auth_callback",
  ]

  assigned_users  = var.auth_assigned_users
  assigned_groups = var.auth_assigned_groups

  tags = local.tags
}

#-------------------------------------------------------------------------------
# Easy Auth via AzAPI (not supported in azurerm_container_app)
# One authConfig per Container App listed in var.auth_app_configs.
#-------------------------------------------------------------------------------
resource "azapi_resource" "container_app_easy_auth" {
  for_each = var.enable_container_app_auth ? {
    for app_name, cfg in var.auth_app_configs :
    app_name => cfg
    if contains(keys(module.container_apps.container_app_ids), app_name)
  } : {}
  type      = "Microsoft.App/containerApps/authConfigs@2024-03-01"
  name      = "current"
  parent_id = module.container_apps.container_app_ids[each.key]

  body = {
    properties = {
      platform = {
        enabled = true
      }
      globalValidation = {
        unauthenticatedClientAction = each.value.unauthenticated_action
        excludedPaths               = each.value.excluded_paths
      }
      identityProviders = {
        azureActiveDirectory = {
          enabled           = true
          isAutoProvisioned = false
          registration = {
            clientId                = module.entra_auth[0].client_id
            clientSecretSettingName = "microsoft-provider-authentication-secret"
            openIdIssuer            = "https://login.microsoftonline.com/${module.entra_auth[0].tenant_id}/v2.0"
          }
          validation = {
            allowedAudiences = [
              "api://${module.entra_auth[0].client_id}",
              module.entra_auth[0].client_id
            ]
          }
        }
      }
    }
  }

  depends_on = [module.container_apps]
}
