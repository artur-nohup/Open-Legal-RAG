# VPN Gateway VM

WireGuard site-to-site tunnel to corporate network (`REDACTED`). OpenVPN client kept as fallback.

## Quick Connect

```bash
# SSH into the VM
ssh azureuser@REDACTED

# Check WireGuard tunnel status
vpn-status

# Check corporate connectivity
ping REDACTED        # MSSQL server
sql-query --list-databases
smb-ls
```

## WireGuard (Site-to-Site — Active)

The VM connects to the corporate network via a permanent WireGuard tunnel.
The tunnel auto-starts at boot and re-establishes via PersistentKeepalive.

### Our Side (Azure)

| Field | Value |
|---|---|
| **Public IP** | `REDACTED` (static, persists across reboots) |
| **Private IP** | `10.0.1.5` (static, `private-endpoints` subnet) |
| **Tunnel IP** | `REDACTED` |
| **Listen port** | `51820` (UDP) |
| **Public key** | `REDACTED` |
| **Private key** | Stored in Key Vault (`wg-private-key`), loaded at boot |

### Corporate Side (REDACTED)

| Field | Value |
|---|---|
| **Public IP** | `REDACTED` |
| **Tunnel IP** | `REDACTED` |
| **Listen port** | `51820` (UDP) |
| **Public key** | `REDACTED` |
| **Corporate subnet** | `REDACTED` |
| **Router** | REDACTED |

### Key Persistence

The VM's WireGuard private key is stored in Key Vault (`wg-private-key`).
On boot, cloud-init fetches it via managed identity. This means:
- VM recreation (e.g., cloud-init change) keeps the same keypair
- No need to re-exchange keys with the IT admin after recreation
- If the KV secret is deleted, the VM generates an ephemeral key and logs a warning

### Tunnel Configuration

Managed via Terraform variables in `dev/terraform.tfvars`:
```hcl
vpn_remote_gateway_ip    = "REDACTED"
vpn_remote_subnets       = ["REDACTED", "REDACTED"]
vpn_remote_wg_public_key = "REDACTED"
```

### What Breaks the Tunnel

| Event | Impact | Fix |
|---|---|---|
| VM restart/deallocation | Auto-recovers (WG starts at boot, keepalive re-establishes) | Nothing |
| `terraform apply` (VM recreation) | Key survives via KV, public IP is static | Tunnel auto-starts |
| Corporate IP changes | Tunnel dies | Update `vpn_remote_gateway_ip` in tfvars + apply |
| Corporate UTM reboot (unsaved config) | Tunnel dies on their side | Call IT admin |
| KV secret `wg-private-key` deleted | New ephemeral key on next recreation | Re-exchange keys with IT admin |

### Deployment Gotchas

**Never use `terraform apply -target` for the VPN gateway module.**
The VM's managed identity needs Key Vault RBAC (`Key Vault Secrets User`) to fetch the WG key at boot.
When using `-target=module.vpn_gateway[0]`, the dependent `azurerm_role_assignment.vpn_kv_secrets[0]`
is NOT created, so cloud-init can't access Key Vault and falls back to an ephemeral key.
Always run a full `terraform apply` so role assignments are created alongside the VM.

**RBAC propagation takes up to 5 minutes.**
Cloud-init waits up to 5 minutes (30 attempts × 10s) for Key Vault access.
In rare cases this isn't enough. If the VM boots with the wrong public key
(check `sudo cat /etc/wireguard/publickey`), run:
```bash
sudo /usr/local/bin/fetch-wg-key
sudo wg-quick down wg0 && sudo wg-quick up wg0
```

**Seeding the WG private key is a one-time manual step.**
Generate a keypair and seed the private key to Key Vault before the first deploy:
```bash
brew install wireguard-tools  # macOS
wg genkey | tee /tmp/wg-priv | wg pubkey > /tmp/wg-pub
az keyvault secret set --vault-name REDACTED \
  --name wg-private-key --value "$(cat /tmp/wg-priv)"
cat /tmp/wg-pub  # give to IT admin
rm /tmp/wg-priv
```

**NSG SSH rules are managed via CLI, not Terraform.**
Terraform sets hardcoded IPs in `allowed_ssh_ips` but these get stale.
After every `terraform apply` that touches NSGs, re-add your current IP (see NSG Note below).

## OpenVPN (Fallback — Disabled)

OpenVPN is installed but disabled (`vpn_enable_openvpn = false`).
To re-enable temporarily:

```bash
ssh azureuser@REDACTED

# Fetch credentials from Key Vault (if not already cached)
sudo fetch-ovpn

# Start OpenVPN (requires MFA push approval)
ovpn-connect

# Check status / disconnect
ovpn-status
ovpn-disconnect
```

### OpenVPN Details

| Field | Value |
|---|---|
| **VPN server** | `REDACTED` (UDP) |
| **Tunnel IP** | `REDACTED` (assigned by server) |
| **Auth** | Certificate + username/password + MFA push notification |

### OpenVPN Credentials (Key Vault)

| KV Secret | Contents |
|---|---|
| `ovpn-config` | Full .ovpn profile (CA cert, client cert, private key) |
| `ovpn-username` | `REDACTED` |
| `ovpn-password` | VPN password |

## SQL Client (Corporate MSSQL)

```bash
sql-query --list-databases
sql-query --list-tables KMS
sql-query -d KMS "SELECT TOP 10 * FROM Dossiers"
sql-query "SELECT @@SERVERNAME, @@VERSION"
```

### Accessible Databases

| Database | Description |
|---|---|
| **KMS** | Case management (Dossiers, Contacts, TimeRecords, Invoices) |
| **REDACTED** | Document management (tblDocument, tblFolder, etc.) |

Server: `REDACTED` at `REDACTED` (SQL Server 2019).

## SMB File Shares (REDACTED)

```bash
smb-ls                                        # list shares
smb-ls DMS                                    # list top-level of DMS share
smb-ls DMS/ContentStore                       # list subdirectory
smb-ls -d KMS_Dokumente/Vorlagen/file.docx    # download file
```

### Available Shares

| Share | Description |
|---|---|
| **DMS** | REDACTED document store (ContentStore with hex-sharded directories) |
| **KMS_Dokumente** | KMS documents (Aktendokumente, Vorlagen, Word_Vorlagen, eRechnungen) |
| **DokumentEingang** | Incoming documents |
| **Collector$** | Document collector |

Server: `REDACTED` at `REDACTED` (SMB/445).

## VM Details

| Field | Value |
|---|---|
| **Public IP** | `REDACTED` (static) |
| **Private IP** | `10.0.1.5` (static, `private-endpoints` 10.0.1.0/24) |
| **SSH user** | `azureuser` |
| **VM size** | `Standard_B2ats_v2` (~€7/mo) |
| **OS** | Ubuntu 24.04 LTS |
| **Region** | germanywestcentral |

## Network Topology

```
Internet
  │
  ├── REDACTED (VM public IP, static)
  │     │
  │     ├── eth0: 10.0.1.5 (Azure private-endpoints subnet)
  │     │     └── 10.0.1.4 = blob storage PE (REDACTED)
  │     │
  │     └── wg0: REDACTED (WireGuard tunnel)
  │           └── REDACTED = corporate network (REDACTED)
  │                 ├── REDACTED = REDACTED (MSSQL, port 1440)
  │                 ├── REDACTED = REDACTED (SMB file shares)
  │                 ├── REDACTED = DNS
  │                 ├── REDACTED = server
  │                 └── REDACTED = server
  │
  └── REDACTED (corporate WireGuard endpoint)
```

## Credentials (Key Vault)

All secrets in `REDACTED`:

| KV Secret | Contents |
|---|---|
| `wg-private-key` | WireGuard private key (persistent across VM recreations) |
| `ovpn-config` | OpenVPN profile (fallback) |
| `ovpn-username` | OpenVPN username (fallback) |
| `ovpn-password` | OpenVPN password (fallback) |
| `sql-corp-host` | MSSQL server IP (`REDACTED`) |
| `sql-corp-port` | MSSQL port (`1440`) |
| `sql-corp-user` | MSSQL username |
| `sql-corp-password` | MSSQL password |
| `smb-corp-user` | SMB/AD username |
| `smb-corp-password` | SMB/AD password |

## Helper Commands

| Command | Description |
|---|---|
| `vpn-status` | Show WireGuard status + public key |
| `vpn-configure` | Manually configure WireGuard peer |
| `ovpn-connect` | Start OpenVPN in tmux (fallback) |
| `ovpn-disconnect` | Stop OpenVPN |
| `ovpn-status` | Show OpenVPN tunnel status |
| `sql-query` | Run SQL queries against corporate MSSQL |
| `smb-ls` | Browse and download from corporate SMB shares |
| `sudo fetch-wg-key` | Re-fetch WireGuard key from Key Vault |
| `sudo fetch-ovpn` | Re-fetch OpenVPN config from Key Vault |
| `sudo fetch-sql-creds` | Re-fetch MSSQL credentials |
| `sudo fetch-smb-creds` | Re-fetch SMB credentials |
| `sync-status` | Show doc-sync daemon status |
| `sync-update` | Deploy latest sync-daemon code |

## NSG Note

SSH access requires your IP in both NSGs. If SSH times out after IP change:

```bash
MY_IP=$(curl -sf https://ifconfig.me)
az network nsg rule update --resource-group REDACTED \
  --nsg-name nsg-private-endpoints --name AllowSSH-VPN \
  --source-address-prefixes "$MY_IP/32" --output none
az network nsg rule update --resource-group REDACTED \
  --nsg-name REDACTED --name AllowSSH \
  --source-address-prefixes "$MY_IP/32" --output none
```

## IT Admin Contact Info

For tunnel issues on the corporate side (REDACTED), the IT admin needs:
- Our public key: `REDACTED`
- Our endpoint: `REDACTED`
- Our tunnel IP: `REDACTED`
- Our subnet: `10.0.1.0/24`
