#===============================================================================
# Optional Entra ID App Registration for workspace auth.
# Requires azuread provider. Gated by var.enable_entra_auth.
#===============================================================================

resource "azuread_application" "ws" {
  count        = var.enable_entra_auth ? 1 : 0
  display_name = "ws-${var.resource_group_name}"

  sign_in_audience = "AzureADMyOrg"

  api {
    requested_access_token_version = 2
  }

  public_client {
    redirect_uris = ["https://login.microsoftonline.com/common/oauth2/nativeclient"]
  }

  required_resource_access {
    resource_app_id = "00000003-0000-0000-c000-000000000000" # Microsoft Graph

    resource_access {
      id   = "e1fe6dd8-ba31-4d61-89e7-88639da4683d" # User.Read
      type = "Scope"
    }
  }
}
