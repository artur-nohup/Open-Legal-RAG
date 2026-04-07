#===============================================================================
# Entra ID Authentication Module
# Provisions a shared App Registration, Service Principal, client secret,
# user/group assignments, and automated admin consent for User.Read.
# Designed to protect multiple Container Apps with a single identity.
#===============================================================================

data "azuread_client_config" "current" {}

#-------------------------------------------------------------------------------
# App Registration
#-------------------------------------------------------------------------------
resource "azuread_application" "this" {
  display_name            = var.display_name
  sign_in_audience        = var.sign_in_audience
  owners                  = distinct(concat([data.azuread_client_config.current.object_id], var.additional_owners))
  prevent_duplicate_names = true

  api {
    requested_access_token_version = 2

    oauth2_permission_scope {
      admin_consent_description  = "Access MCP search tools on behalf of the user"
      admin_consent_display_name = "MCP.Tools"
      id                         = "REDACTED-SCOPE-ID"
      enabled                    = true
      type                       = "User"
      user_consent_description   = "Access MCP search tools"
      user_consent_display_name  = "MCP.Tools"
      value                      = "MCP.Tools"
    }
  }

  web {
    redirect_uris = var.redirect_uris

    implicit_grant {
      id_token_issuance_enabled = true
    }
  }

  single_page_application {
    redirect_uris = var.spa_redirect_uris
  }

  required_resource_access {
    resource_app_id = "00000003-0000-0000-c000-000000000000" # Microsoft Graph

    resource_access {
      id   = "e1fe6dd8-ba31-4d61-89e7-88639da4683d" # User.Read
      type = "Scope"
    }
  }

  tags = values(var.tags)

  # identifier_uris managed by azuread_application_identifier_uri below;
  # ignore here so app updates don't wipe the URI.
  lifecycle {
    ignore_changes = [identifier_uris]
  }
}

#-------------------------------------------------------------------------------
# Application ID URI (cannot self-reference in azuread_application block)
#-------------------------------------------------------------------------------
resource "azuread_application_identifier_uri" "api" {
  application_id = azuread_application.this.id
  identifier_uri = "api://${azuread_application.this.client_id}"
}

#-------------------------------------------------------------------------------
# Service Principal
#-------------------------------------------------------------------------------
resource "azuread_service_principal" "this" {
  client_id                    = azuread_application.this.client_id
  app_role_assignment_required = var.require_assignment
}

#-------------------------------------------------------------------------------
# Client Secret (for Easy Auth)
#-------------------------------------------------------------------------------
resource "azuread_application_password" "this" {
  application_id    = azuread_application.this.id
  display_name      = "container-app-auth"
  end_date_relative = var.client_secret_expiry
}

#-------------------------------------------------------------------------------
# User Assignments (default access role)
#-------------------------------------------------------------------------------
resource "azuread_app_role_assignment" "users" {
  for_each = var.assigned_users

  app_role_id         = "00000000-0000-0000-0000-000000000000" # Default access
  principal_object_id = each.value
  resource_object_id  = azuread_service_principal.this.object_id
}

#-------------------------------------------------------------------------------
# Group Assignments (default access role)
#-------------------------------------------------------------------------------
resource "azuread_app_role_assignment" "groups" {
  for_each = var.assigned_groups

  app_role_id         = "00000000-0000-0000-0000-000000000000" # Default access
  principal_object_id = each.value
  resource_object_id  = azuread_service_principal.this.object_id
}

#-------------------------------------------------------------------------------
# Automated Admin Consent for User.Read
# Eliminates the manual portal step that was blocking enablement.
#-------------------------------------------------------------------------------
data "azuread_service_principal" "msgraph" {
  client_id = "00000003-0000-0000-c000-000000000000" # Microsoft Graph
}

resource "azuread_service_principal_delegated_permission_grant" "user_read" {
  service_principal_object_id          = azuread_service_principal.this.object_id
  resource_service_principal_object_id = data.azuread_service_principal.msgraph.object_id
  claim_values                         = ["User.Read"]
}
