#!/usr/bin/env bash
set -euo pipefail

# Entra ID App Registration client ID
# Find via: az ad app list --display-name <app-registration-name> --query '[0].appId' -o tsv
CLIENT_ID="${ENTRA_CLIENT_ID:?Set ENTRA_CLIENT_ID to the app registration client ID}"

FQDN="REDACTED.azurecontainerapps.io"

echo "Acquiring token for api://${CLIENT_ID} ..."
TOKEN=$(az account get-access-token --resource "api://${CLIENT_ID}" --query accessToken -o tsv)

claude mcp add search-mcp \
  --transport http \
  "https://${FQDN}/mcp" \
  --header "Authorization: Bearer ${TOKEN}"

echo "Done. Note: token expires in ~1 hour. Re-run this script to refresh."
