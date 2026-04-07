# Infrastructure Bootstrap

This directory contains scripts to bootstrap the foundational infrastructure needed for GitOps-based deployments.

## Prerequisites

1. **Azure CLI** - [Install instructions](https://aka.ms/installazurecli)
2. **GitHub CLI** - [Install instructions](https://cli.github.com/)
3. **Terraform** - [Install instructions](https://developer.hashicorp.com/terraform/install)

## Login to Cloud Providers

```bash
# Login to Azure
az login

# Login to GitHub
gh auth login
```

## Bootstrap Process

### Step 1: Bootstrap Azure Resources

Creates the Terraform state storage infrastructure:

```bash
chmod +x 01-bootstrap-azure.sh
./01-bootstrap-azure.sh
```

This creates:
- Resource group for Terraform state
- Storage account with versioning enabled
- Blob container for state files

### Step 2: Bootstrap GitHub OIDC

Sets up passwordless authentication between GitHub Actions and Azure:

```bash
chmod +x 02-bootstrap-github.sh
./02-bootstrap-github.sh
```

This creates:
- Azure AD application
- Service principal with Contributor role
- Federated credentials for OIDC (no secrets needed!)
- GitHub repository secrets

## Configuration

Before running, update the configuration variables in each script:

| Variable | Description | Example |
|----------|-------------|---------|
| `PROJECT_NAME` | Project identifier | `REDACTED` |
| `LOCATION` | Azure region | `westeurope` |
| `SUBSCRIPTION_ID` | Azure subscription | `REDACTED` |
| `GITHUB_ORG` | GitHub organization (empty for personal) | `REDACTED` |
| `GITHUB_REPO` | Repository name | `REDACTED` |

## OIDC Authentication

We use OpenID Connect (OIDC) for authentication between GitHub Actions and Azure. This means:

- **No secrets stored in GitHub** - Tokens are issued per workflow run
- **Short-lived credentials** - Tokens expire after the workflow completes
- **Granular access control** - Different credentials per branch/environment
- **Zero Trust architecture** - Follows modern security best practices

### How It Works

```
GitHub Actions                           Azure
    |                                      |
    |-- Request OIDC token from GitHub --> |
    |<-- GitHub issues short-lived JWT --- |
    |                                      |
    |-- Present JWT to Azure AD ---------> |
    |<-- Azure validates and issues token -|
    |                                      |
    |-- Access Azure resources ----------> |
```

## Troubleshooting

### "Not logged in" errors

```bash
az login
gh auth login
```

### Permission errors

Ensure you have:
- Owner or Contributor role on the Azure subscription
- Admin access to the GitHub repository

### Federated credential already exists

This is normal if running the script again. Existing credentials are skipped.

## Next Steps

After bootstrap completes:

1. Update `backend.tf` files with the storage account details
2. Run `terraform init` in each environment directory
3. Create a PR to test the GitHub Actions workflows
4. Add required reviewers to the production environment in GitHub
