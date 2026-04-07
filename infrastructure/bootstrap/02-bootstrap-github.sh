#!/bin/bash
#===============================================================================
# GitHub OIDC Bootstrap Script
# Sets up Azure AD application and federated credentials for GitHub Actions
#
# Prerequisites:
#   - Azure CLI installed and logged in (az login)
#   - GitHub CLI installed and logged in (gh auth login)
#   - Permissions to create Azure AD applications
#   - Permissions to create GitHub secrets
#
# Usage:
#   ./02-bootstrap-github.sh
#
# This script creates:
#   1. Azure AD application for GitHub Actions
#   2. Service principal with Contributor role
#   3. Federated credentials for OIDC authentication
#   4. GitHub repository secrets
#===============================================================================

set -euo pipefail

#-------------------------------------------------------------------------------
# Configuration - Update these values for your environment
#-------------------------------------------------------------------------------
PROJECT_NAME="REDACTED"
SUBSCRIPTION_ID="${AZURE_SUBSCRIPTION_ID:-REDACTED}"

# GitHub configuration - update these
GITHUB_ORG="REDACTED"
GITHUB_REPO="REDACTED"

# Azure AD App name
APP_DISPLAY_NAME="GitHub Actions OIDC - ${PROJECT_NAME}"

#-------------------------------------------------------------------------------
# Color output helpers
#-------------------------------------------------------------------------------
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

info() { echo -e "${GREEN}[INFO]${NC} $1"; }
warn() { echo -e "${YELLOW}[WARN]${NC} $1"; }
error() { echo -e "${RED}[ERROR]${NC} $1"; exit 1; }
step() { echo -e "${BLUE}[STEP]${NC} $1"; }

#-------------------------------------------------------------------------------
# Pre-flight checks
#-------------------------------------------------------------------------------
info "Running pre-flight checks..."

if ! command -v az &> /dev/null; then
    error "Azure CLI is not installed. Install from: https://aka.ms/installazurecli"
fi

if ! command -v gh &> /dev/null; then
    error "GitHub CLI is not installed. Install from: https://cli.github.com/"
fi

if ! az account show &> /dev/null; then
    error "Not logged in to Azure. Run 'az login' first."
fi

if ! gh auth status &> /dev/null; then
    error "Not logged in to GitHub. Run 'gh auth login' first."
fi

#-------------------------------------------------------------------------------
# Get subscription and tenant info
#-------------------------------------------------------------------------------
step "Fetching Azure subscription info..."
az account set --subscription "${SUBSCRIPTION_ID}"

TENANT_ID=$(az account show --query "tenantId" -o tsv)
SUBSCRIPTION_NAME=$(az account show --query "name" -o tsv)

info "Subscription: ${SUBSCRIPTION_NAME}"
info "Subscription ID: ${SUBSCRIPTION_ID}"
info "Tenant ID: ${TENANT_ID}"

#-------------------------------------------------------------------------------
# Determine full repository name
#-------------------------------------------------------------------------------
if [ -n "${GITHUB_ORG}" ]; then
    REPO_FULL_NAME="${GITHUB_ORG}/${GITHUB_REPO}"
else
    GITHUB_USER=$(gh api user --jq '.login')
    REPO_FULL_NAME="${GITHUB_USER}/${GITHUB_REPO}"
fi

info "GitHub Repository: ${REPO_FULL_NAME}"

#-------------------------------------------------------------------------------
# Check if Azure AD app already exists
#-------------------------------------------------------------------------------
step "Checking for existing Azure AD application..."
EXISTING_APP_ID=$(az ad app list --display-name "${APP_DISPLAY_NAME}" --query "[0].appId" -o tsv 2>/dev/null || true)

if [ -n "${EXISTING_APP_ID}" ] && [ "${EXISTING_APP_ID}" != "null" ]; then
    warn "Azure AD application already exists: ${EXISTING_APP_ID}"
    APP_ID="${EXISTING_APP_ID}"
else
    step "Creating Azure AD application..."
    APP_ID=$(az ad app create \
        --display-name "${APP_DISPLAY_NAME}" \
        --query "appId" -o tsv)
    info "Created Azure AD application: ${APP_ID}"
fi

#-------------------------------------------------------------------------------
# Create or get Service Principal
#-------------------------------------------------------------------------------
step "Setting up service principal..."
SP_OBJECT_ID=$(az ad sp list --filter "appId eq '${APP_ID}'" --query "[0].id" -o tsv 2>/dev/null || true)

if [ -n "${SP_OBJECT_ID}" ] && [ "${SP_OBJECT_ID}" != "null" ]; then
    warn "Service principal already exists"
else
    SP_OBJECT_ID=$(az ad sp create --id "${APP_ID}" --query "id" -o tsv)
    info "Created service principal"
fi

#-------------------------------------------------------------------------------
# Add MS Graph API permissions for Entra ID management
# These allow the OIDC SP to manage app registrations it owns,
# assign users/groups to apps, and grant admin consent for User.Read.
# After adding, an admin must run: az ad app permission admin-consent --id "${APP_ID}"
#-------------------------------------------------------------------------------
step "Adding MS Graph API permissions..."

MSGRAPH_APP_ID="00000003-0000-0000-c000-000000000000"

# Application.ReadWrite.OwnedBy — manage owned app registrations
az ad app permission add --id "${APP_ID}" \
    --api "${MSGRAPH_APP_ID}" \
    --api-permissions 18a4783c-866b-4cc7-a460-3d5e5662c884=Role 2>/dev/null || true

# AppRoleAssignment.ReadWrite.All — assign users/groups to apps
az ad app permission add --id "${APP_ID}" \
    --api "${MSGRAPH_APP_ID}" \
    --api-permissions 06b708a9-e830-4db3-a914-8e69da51d44f=Role 2>/dev/null || true

# Application.Read.All — read app metadata (required alongside AppRoleAssignment)
az ad app permission add --id "${APP_ID}" \
    --api "${MSGRAPH_APP_ID}" \
    --api-permissions 9a5d68dd-52b0-4cc2-bd40-abcf44ac3a30=Role 2>/dev/null || true

# DelegatedPermissionGrant.ReadWrite.All — grant admin consent for User.Read
az ad app permission add --id "${APP_ID}" \
    --api "${MSGRAPH_APP_ID}" \
    --api-permissions 8e8e4742-1d95-4f68-9d56-6ee75648c72a=Role 2>/dev/null || true

info "MS Graph API permissions added. Admin consent required (see output below)."

#-------------------------------------------------------------------------------
# Assign roles at subscription scope
#-------------------------------------------------------------------------------
assign_role() {
    local ROLE_NAME="$1"
    step "Assigning ${ROLE_NAME} role..."

    ROLE_EXISTS=$(az role assignment list \
        --assignee "${SP_OBJECT_ID}" \
        --role "${ROLE_NAME}" \
        --scope "/subscriptions/${SUBSCRIPTION_ID}" \
        --query "[0].id" -o tsv 2>/dev/null || true)

    if [ -n "${ROLE_EXISTS}" ] && [ "${ROLE_EXISTS}" != "null" ]; then
        warn "${ROLE_NAME} role already assigned"
    else
        az role assignment create \
            --role "${ROLE_NAME}" \
            --subscription "${SUBSCRIPTION_ID}" \
            --assignee-object-id "${SP_OBJECT_ID}" \
            --assignee-principal-type ServicePrincipal \
            --scope "/subscriptions/${SUBSCRIPTION_ID}"
        info "Assigned ${ROLE_NAME} role"
    fi
}

# Contributor: create and manage Azure resources
assign_role "Contributor"

# User Access Administrator: create RBAC role assignments (e.g. AI Search -> Storage)
assign_role "User Access Administrator"

#-------------------------------------------------------------------------------
# Create Federated Credentials
#-------------------------------------------------------------------------------
create_federated_credential() {
    local NAME="$1"
    local SUBJECT="$2"
    local DESCRIPTION="$3"

    step "Creating federated credential: ${NAME}"

    # Check if credential exists
    EXISTING=$(az ad app federated-credential list --id "${APP_ID}" --query "[?name=='${NAME}'].name" -o tsv 2>/dev/null || true)

    if [ -n "${EXISTING}" ]; then
        warn "Federated credential ${NAME} already exists, skipping"
        return
    fi

    az ad app federated-credential create \
        --id "${APP_ID}" \
        --parameters "{
            \"name\": \"${NAME}\",
            \"issuer\": \"https://token.actions.githubusercontent.com\",
            \"subject\": \"${SUBJECT}\",
            \"description\": \"${DESCRIPTION}\",
            \"audiences\": [\"api://AzureADTokenExchange\"]
        }"
    info "Created federated credential: ${NAME}"
}

# Create credential for main branch deployments
create_federated_credential \
    "GitHubActions-MainBranch" \
    "repo:${REPO_FULL_NAME}:ref:refs/heads/main" \
    "Deployments from main branch"

# Create credential for pull request validation
create_federated_credential \
    "GitHubActions-PullRequest" \
    "repo:${REPO_FULL_NAME}:pull_request" \
    "Pull request validation"

# Create credential for development environment
create_federated_credential \
    "GitHubActions-Environment-development" \
    "repo:${REPO_FULL_NAME}:environment:development" \
    "Deployments to development environment"

# NOTE: When you add staging/prod later, add these federated credentials:
# az ad app federated-credential create --id "$APP_ID" --parameters '{
#     "name": "GitHubActions-Environment-staging",
#     "issuer": "https://token.actions.githubusercontent.com",
#     "subject": "repo:YOUR_REPO:environment:staging",
#     "audiences": ["api://AzureADTokenExchange"]
# }'

#-------------------------------------------------------------------------------
# Set GitHub repository secrets
#-------------------------------------------------------------------------------
step "Setting GitHub repository secrets..."

gh secret set AZURE_CLIENT_ID \
    --body "${APP_ID}" \
    --repo "${REPO_FULL_NAME}" 2>/dev/null || warn "Could not set AZURE_CLIENT_ID (may need permissions)"

gh secret set AZURE_TENANT_ID \
    --body "${TENANT_ID}" \
    --repo "${REPO_FULL_NAME}" 2>/dev/null || warn "Could not set AZURE_TENANT_ID (may need permissions)"

gh secret set AZURE_SUBSCRIPTION_ID \
    --body "${SUBSCRIPTION_ID}" \
    --repo "${REPO_FULL_NAME}" 2>/dev/null || warn "Could not set AZURE_SUBSCRIPTION_ID (may need permissions)"

info "GitHub secrets configured"

#-------------------------------------------------------------------------------
# Create GitHub environments with protection rules
#-------------------------------------------------------------------------------
step "Creating GitHub environments..."

# Create development environment
gh api --method PUT "repos/${REPO_FULL_NAME}/environments/development" \
    --field wait_timer=0 2>/dev/null || warn "Could not create development environment"

info "GitHub environment created"

# NOTE: When you're ready for staging/prod, run:
# gh api --method PUT "repos/OWNER/REPO/environments/staging"
# gh api --method PUT "repos/OWNER/REPO/environments/production"

#-------------------------------------------------------------------------------
# Output configuration
#-------------------------------------------------------------------------------
echo ""
echo "=============================================================================="
echo "GitHub OIDC Bootstrap Complete!"
echo "=============================================================================="
echo ""
echo "Azure AD Application:"
echo "  Display Name:     ${APP_DISPLAY_NAME}"
echo "  Client ID:        ${APP_ID}"
echo "  Tenant ID:        ${TENANT_ID}"
echo "  Subscription ID:  ${SUBSCRIPTION_ID}"
echo ""
echo "GitHub Repository:"
echo "  Repository:       ${REPO_FULL_NAME}"
echo "  Secrets set:      AZURE_CLIENT_ID, AZURE_TENANT_ID, AZURE_SUBSCRIPTION_ID"
echo ""
echo "Federated Credentials:"
echo "  - Main branch deployments"
echo "  - Pull request validation"
echo "  - Development environment"
echo ""
echo "=============================================================================="
echo "Next steps:"
echo "  1. Review GitHub environments and add required reviewers for production"
echo "  2. Run 'terraform init' in your environment directories"
echo "  3. Create a PR to test the GitHub Actions workflows"
echo "=============================================================================="
