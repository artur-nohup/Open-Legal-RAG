#!/bin/bash
#===============================================================================
# Azure Bootstrap Script
# Creates foundational Azure resources for Terraform state management
#
# Prerequisites:
#   - Azure CLI installed and logged in (az login)
#   - Sufficient permissions to create resources
#
# Usage:
#   ./01-bootstrap-azure.sh
#
# This script creates:
#   1. Resource group for Terraform state
#   2. Storage account with versioning enabled
#   3. Blob container for state files
#   4. Resource group for the AI Search application
#===============================================================================

set -euo pipefail

#-------------------------------------------------------------------------------
# Configuration - Update these values for your environment
#-------------------------------------------------------------------------------
PROJECT_NAME="REDACTED"
LOCATION="westeurope"
SUBSCRIPTION_ID="${AZURE_SUBSCRIPTION_ID:-REDACTED}"

# Derived names
STATE_RG_NAME="rg-${PROJECT_NAME}-tfstate"
STATE_STORAGE_NAME="st${PROJECT_NAME//[-_]/}tfstate"
STATE_CONTAINER_NAME="tfstate"

#-------------------------------------------------------------------------------
# Color output helpers
#-------------------------------------------------------------------------------
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

info() { echo -e "${GREEN}[INFO]${NC} $1"; }
warn() { echo -e "${YELLOW}[WARN]${NC} $1"; }
error() { echo -e "${RED}[ERROR]${NC} $1"; exit 1; }

#-------------------------------------------------------------------------------
# Pre-flight checks
#-------------------------------------------------------------------------------
info "Running pre-flight checks..."

if ! command -v az &> /dev/null; then
    error "Azure CLI is not installed. Install from: https://aka.ms/installazurecli"
fi

# Check if logged in
if ! az account show &> /dev/null; then
    error "Not logged in to Azure. Run 'az login' first."
fi

#-------------------------------------------------------------------------------
# Set subscription
#-------------------------------------------------------------------------------
info "Setting Azure subscription to: ${SUBSCRIPTION_ID}"
az account set --subscription "${SUBSCRIPTION_ID}"

CURRENT_SUB=$(az account show --query "name" -o tsv)
info "Using subscription: ${CURRENT_SUB}"

#-------------------------------------------------------------------------------
# Create Resource Group for Terraform State
#-------------------------------------------------------------------------------
info "Creating resource group for Terraform state: ${STATE_RG_NAME}"

if az group show --name "${STATE_RG_NAME}" &> /dev/null; then
    warn "Resource group ${STATE_RG_NAME} already exists, skipping creation"
else
    az group create \
        --name "${STATE_RG_NAME}" \
        --location "${LOCATION}" \
        --tags \
            "Project=${PROJECT_NAME}" \
            "Purpose=TerraformState" \
            "ManagedBy=Bootstrap"
    info "Resource group created successfully"
fi

#-------------------------------------------------------------------------------
# Create Storage Account for Terraform State
#-------------------------------------------------------------------------------
info "Creating storage account for Terraform state: ${STATE_STORAGE_NAME}"

if az storage account show --name "${STATE_STORAGE_NAME}" --resource-group "${STATE_RG_NAME}" &> /dev/null; then
    warn "Storage account ${STATE_STORAGE_NAME} already exists, skipping creation"
else
    az storage account create \
        --resource-group "${STATE_RG_NAME}" \
        --name "${STATE_STORAGE_NAME}" \
        --sku Standard_LRS \
        --kind StorageV2 \
        --location "${LOCATION}" \
        --encryption-services blob \
        --min-tls-version TLS1_2 \
        --allow-blob-public-access false \
        --https-only true \
        --tags \
            "Project=${PROJECT_NAME}" \
            "Purpose=TerraformState" \
            "ManagedBy=Bootstrap"
    info "Storage account created successfully"
fi

#-------------------------------------------------------------------------------
# Enable blob versioning for state recovery
#-------------------------------------------------------------------------------
info "Enabling blob versioning for state recovery..."
az storage account blob-service-properties update \
    --account-name "${STATE_STORAGE_NAME}" \
    --resource-group "${STATE_RG_NAME}" \
    --enable-versioning true \
    --enable-delete-retention true \
    --delete-retention-days 30

#-------------------------------------------------------------------------------
# Create blob container for Terraform state
#-------------------------------------------------------------------------------
info "Creating blob container: ${STATE_CONTAINER_NAME}"

# Get storage account key for container creation
STORAGE_KEY=$(az storage account keys list \
    --resource-group "${STATE_RG_NAME}" \
    --account-name "${STATE_STORAGE_NAME}" \
    --query "[0].value" -o tsv)

if az storage container show \
    --name "${STATE_CONTAINER_NAME}" \
    --account-name "${STATE_STORAGE_NAME}" \
    --account-key "${STORAGE_KEY}" &> /dev/null; then
    warn "Container ${STATE_CONTAINER_NAME} already exists, skipping creation"
else
    az storage container create \
        --name "${STATE_CONTAINER_NAME}" \
        --account-name "${STATE_STORAGE_NAME}" \
        --account-key "${STORAGE_KEY}"
    info "Container created successfully"
fi

#-------------------------------------------------------------------------------
# Output configuration
#-------------------------------------------------------------------------------
echo ""
echo "=============================================================================="
echo "Azure Bootstrap Complete!"
echo "=============================================================================="
echo ""
echo "Terraform Backend Configuration:"
echo "  Resource Group:   ${STATE_RG_NAME}"
echo "  Storage Account:  ${STATE_STORAGE_NAME}"
echo "  Container:        ${STATE_CONTAINER_NAME}"
echo ""
echo "Add this to your backend.tf files:"
echo ""
cat << EOF
terraform {
  backend "azurerm" {
    resource_group_name  = "${STATE_RG_NAME}"
    storage_account_name = "${STATE_STORAGE_NAME}"
    container_name       = "${STATE_CONTAINER_NAME}"
    key                  = "<environment>/terraform.tfstate"
    use_oidc             = true
  }
}
EOF
echo ""
echo "=============================================================================="
echo "Next steps:"
echo "  1. Run ./02-bootstrap-github.sh to set up GitHub OIDC authentication"
echo "  2. Update backend.tf files in each environment with these values"
echo "=============================================================================="
