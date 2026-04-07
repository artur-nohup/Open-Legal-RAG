#===============================================================================
# VPN Gateway VM Module
# WireGuard site-to-site + OpenVPN client on a minimal Linux VM
#===============================================================================

#-------------------------------------------------------------------------------
# Public IP (static, Standard SKU for zone-resilience)
#-------------------------------------------------------------------------------
resource "azurerm_public_ip" "this" {
  name                = "pip-${var.name}"
  resource_group_name = var.resource_group_name
  location            = var.location
  allocation_method   = "Static"
  sku                 = "Standard"
  tags                = var.tags
}

#-------------------------------------------------------------------------------
# Network Security Group — WireGuard + SSH
#-------------------------------------------------------------------------------
resource "azurerm_network_security_group" "this" {
  name                = "nsg-${var.name}"
  resource_group_name = var.resource_group_name
  location            = var.location
  tags                = var.tags

  security_rule {
    name                       = "AllowWireGuard"
    priority                   = 100
    direction                  = "Inbound"
    access                     = "Allow"
    protocol                   = "Udp"
    source_port_range          = "*"
    destination_port_range     = tostring(var.wg_port)
    source_address_prefix      = var.remote_gateway_ip != "" ? var.remote_gateway_ip : "*"
    destination_address_prefix = "*"
  }

  dynamic "security_rule" {
    for_each = length(var.allowed_ssh_ips) > 0 ? [1] : []
    content {
      name                       = "AllowSSH"
      priority                   = 200
      direction                  = "Inbound"
      access                     = "Allow"
      protocol                   = "Tcp"
      source_port_range          = "*"
      destination_port_range     = "22"
      source_address_prefixes    = var.allowed_ssh_ips
      destination_address_prefix = "*"
    }
  }

  security_rule {
    name                       = "DenyAllInbound"
    priority                   = 4096
    direction                  = "Inbound"
    access                     = "Deny"
    protocol                   = "*"
    source_port_range          = "*"
    destination_port_range     = "*"
    source_address_prefix      = "*"
    destination_address_prefix = "*"
  }
}

#-------------------------------------------------------------------------------
# NIC
#-------------------------------------------------------------------------------
resource "azurerm_network_interface" "this" {
  name                  = "nic-${var.name}"
  resource_group_name   = var.resource_group_name
  location              = var.location
  ip_forwarding_enabled = true
  tags                  = var.tags

  ip_configuration {
    name                          = "primary"
    subnet_id                     = var.subnet_id
    private_ip_address_allocation = var.private_ip_address != "" ? "Static" : "Dynamic"
    private_ip_address            = var.private_ip_address != "" ? var.private_ip_address : null
    public_ip_address_id          = azurerm_public_ip.this.id
  }
}

resource "azurerm_network_interface_security_group_association" "this" {
  network_interface_id      = azurerm_network_interface.this.id
  network_security_group_id = azurerm_network_security_group.this.id
}

#-------------------------------------------------------------------------------
# Cloud-init
#-------------------------------------------------------------------------------
locals {
  cloud_init = <<-CLOUDINIT
    #cloud-config
    # v2 - rebuilt after billing suspension
    package_update: true
    packages:
      - wireguard
      - wireguard-tools
      - openvpn
      - net-tools
      - iptables-persistent
      - jq
      - tmux
      - python3-pymssql
      - smbclient
      # sync-daemon dependencies
      - python3-venv
      - python3-dev
      - cifs-utils
      - unixodbc-dev
      - gcc

    write_files:
      - path: /etc/sysctl.d/99-wireguard.conf
        content: |
          net.ipv4.ip_forward = 1
          net.ipv4.conf.all.accept_redirects = 0
          net.ipv4.conf.all.send_redirects = 0

      - path: /usr/local/bin/fetch-ovpn
        permissions: '0755'
        content: |
          #!/bin/bash
          # Fetch .ovpn profile + credentials from Key Vault via managed identity
          set -euo pipefail
          VAULT_NAME="${var.key_vault_name}"

          echo "Fetching IMDS access token..."
          TOKEN=$(curl -sf -H "Metadata:true" \
            "http://169.254.169.254/metadata/identity/oauth2/token?api-version=2018-02-01&resource=https%3A%2F%2Fvault.azure.net" \
            | jq -r '.access_token')

          if [ -z "$TOKEN" ] || [ "$TOKEN" = "null" ]; then
            echo "ERROR: Could not get access token. Is managed identity enabled?"
            exit 1
          fi

          kv_get() {
            curl -sf -H "Authorization: Bearer $TOKEN" \
              "https://$VAULT_NAME.vault.azure.net/secrets/$1?api-version=7.4" \
              | jq -r '.value // empty'
          }

          # Fetch .ovpn profile
          echo "Fetching ovpn-config..."
          OVPN=$(kv_get ovpn-config)
          if [ -z "$OVPN" ]; then
            echo "ERROR: ovpn-config secret not found in Key Vault."
            exit 1
          fi
          mkdir -p /etc/openvpn
          echo "$OVPN" > /etc/openvpn/client.ovpn
          chmod 600 /etc/openvpn/client.ovpn

          # Fetch credentials
          echo "Fetching credentials..."
          USERNAME=$(kv_get ovpn-username)
          PASSWORD=$(kv_get ovpn-password)

          if [ -n "$USERNAME" ] && [ -n "$PASSWORD" ]; then
            printf '%s\n%s\n' "$USERNAME" "$PASSWORD" > /etc/openvpn/credentials.txt
            chmod 600 /etc/openvpn/credentials.txt
            sed -i 's|^auth-user-pass.*|auth-user-pass /etc/openvpn/credentials.txt|' /etc/openvpn/client.ovpn
            echo "Credentials saved."
          else
            echo "WARN: credentials not found — interactive login required."
          fi

          echo "Done. Profile at /etc/openvpn/client.ovpn"

      - path: /usr/local/bin/ovpn-connect
        permissions: '0755'
        content: |
          #!/bin/bash
          if [ ! -f /etc/openvpn/client.ovpn ]; then
            echo "ERROR: /etc/openvpn/client.ovpn not found."
            echo "Run: sudo fetch-ovpn"
            exit 1
          fi
          if pgrep -x openvpn > /dev/null; then
            echo "OpenVPN is already running."
            echo "  Logs:       sudo tmux attach -t openvpn"
            echo "  Status:     ovpn-status"
            echo "  Disconnect: ovpn-disconnect"
            exit 0
          fi

          echo "Starting OpenVPN... approve the MFA push on your phone."
          sudo tmux new-session -d -s openvpn \
            "openvpn --config /etc/openvpn/client.ovpn --hand-window 120 --auth-retry interact --connect-retry 30 2>&1 | tee /var/log/openvpn-client.log; echo 'OpenVPN exited.'; read"

          for i in $(seq 1 60); do
            if ip addr show tun0 2>/dev/null | grep -q 'inet '; then
              echo ""
              echo "=== CONNECTED ==="
              ip addr show tun0 | grep 'inet '
              ip route | grep tun0
              echo ""
              echo "Tunnel running in background. Safe to disconnect SSH."
              exit 0
            fi
            sleep 2
          done

          if pgrep -x openvpn > /dev/null; then
            echo "Still waiting for MFA... check your phone."
          else
            echo "Failed:"
            tail -10 /var/log/openvpn-client.log
          fi

      - path: /usr/local/bin/ovpn-disconnect
        permissions: '0755'
        content: |
          #!/bin/bash
          if pgrep -x openvpn > /dev/null; then
            echo "Stopping OpenVPN..."
            sudo killall openvpn
            sleep 1
            sudo tmux kill-session -t openvpn 2>/dev/null
            echo "Disconnected."
          else
            echo "OpenVPN is not running."
          fi

      - path: /usr/local/bin/ovpn-status
        permissions: '0755'
        content: |
          #!/bin/bash
          if pgrep -x openvpn > /dev/null; then
            echo "OpenVPN: RUNNING"
            echo ""
            ip addr show tun0 2>/dev/null | grep 'inet ' || echo "(no tun0)"
            ip route | grep tun0 || echo "(no routes)"
            echo ""
            echo "Logs: sudo tmux attach -t openvpn"
            echo "Stop: ovpn-disconnect"
          else
            echo "OpenVPN: NOT RUNNING"
            echo "Start:  ovpn-connect"
          fi

      - path: /usr/local/bin/fetch-sql-creds
        permissions: '0755'
        content: |
          #!/bin/bash
          # Fetch MSSQL credentials from Key Vault via managed identity
          set -euo pipefail
          VAULT_NAME="${var.key_vault_name}"
          CREDS_FILE="/etc/sql/credentials.json"

          echo "Fetching IMDS access token..."
          TOKEN=$(curl -sf -H "Metadata:true" \
            "http://169.254.169.254/metadata/identity/oauth2/token?api-version=2018-02-01&resource=https%3A%2F%2Fvault.azure.net" \
            | jq -r '.access_token')

          if [ -z "$TOKEN" ] || [ "$TOKEN" = "null" ]; then
            echo "ERROR: Could not get access token."
            exit 1
          fi

          kv_get() {
            curl -sf -H "Authorization: Bearer $TOKEN" \
              "https://$VAULT_NAME.vault.azure.net/secrets/$1?api-version=7.4" \
              | jq -r '.value // empty'
          }

          echo "Fetching SQL credentials..."
          SQL_HOST=$(kv_get sql-corp-host)
          SQL_PORT=$(kv_get sql-corp-port)
          SQL_USER=$(kv_get sql-corp-user)
          SQL_PASS=$(kv_get sql-corp-password)

          if [ -z "$SQL_HOST" ] || [ -z "$SQL_USER" ]; then
            echo "WARN: SQL credentials not found in Key Vault — sql-query will not work."
            exit 0
          fi

          mkdir -p /etc/sql
          jq -n --arg h "$SQL_HOST" --arg p "$${SQL_PORT:-1440}" --arg u "$SQL_USER" --arg pw "$SQL_PASS" \
            '{host:$h, port:($p|tonumber), user:$u, password:$pw}' > "$CREDS_FILE"
          chmod 644 "$CREDS_FILE"
          echo "SQL credentials saved to $CREDS_FILE"

      - path: /usr/local/bin/fetch-smb-creds
        permissions: '0755'
        content: |
          #!/bin/bash
          # Fetch SMB/AD credentials from Key Vault via managed identity
          set -euo pipefail
          VAULT_NAME="${var.key_vault_name}"
          CREDS_FILE="/etc/smb/credentials"

          echo "Fetching IMDS access token..."
          TOKEN=$(curl -sf -H "Metadata:true" \
            "http://169.254.169.254/metadata/identity/oauth2/token?api-version=2018-02-01&resource=https%3A%2F%2Fvault.azure.net" \
            | jq -r '.access_token')

          if [ -z "$TOKEN" ] || [ "$TOKEN" = "null" ]; then
            echo "ERROR: Could not get access token."
            exit 1
          fi

          kv_get() {
            curl -sf -H "Authorization: Bearer $TOKEN" \
              "https://$VAULT_NAME.vault.azure.net/secrets/$1?api-version=7.4" \
              | jq -r '.value // empty'
          }

          echo "Fetching SMB credentials..."
          SMB_USER=$(kv_get smb-corp-user)
          SMB_PASS=$(kv_get smb-corp-password)

          if [ -z "$SMB_USER" ] || [ -z "$SMB_PASS" ]; then
            echo "WARN: SMB credentials not found in Key Vault — smb-ls will not work."
            exit 0
          fi

          mkdir -p /etc/smb
          printf 'username=%s\npassword=%s\n' "$SMB_USER" "$SMB_PASS" > "$CREDS_FILE"
          chmod 644 "$CREDS_FILE"
          echo "SMB credentials saved to $CREDS_FILE"

      - path: /usr/local/bin/smb-ls
        permissions: '0755'
        content: |
          #!/bin/bash
          # Browse corporate SMB shares on REDACTED-server
          # Usage:
          #   smb-ls                         # list shares
          #   smb-ls DMS                     # list top-level of DMS share
          #   smb-ls DMS/ContentStore        # list subdirectory
          #   smb-ls -d DMS/path/file.docx   # download file to current dir
          set -euo pipefail
          CREDS_FILE="/etc/smb/credentials"
          SERVER="REDACTED-CORP-IP"

          if [ ! -f "$CREDS_FILE" ]; then
            echo "ERROR: $CREDS_FILE not found. Run: sudo fetch-smb-creds" >&2
            exit 1
          fi

          SMB_USER=$(grep '^username=' "$CREDS_FILE" | cut -d= -f2-)
          SMB_PASS=$(grep '^password=' "$CREDS_FILE" | cut -d= -f2-)
          AUTH="$SMB_USER%$SMB_PASS"

          if [ "$${1:-}" = "-d" ]; then
            # Download mode
            shift
            FULLPATH="$${1:?Usage: smb-ls -d SHARE/path/to/file}"
            SHARE="$${FULLPATH%%/*}"
            REMOTEFILE="$${FULLPATH#*/}"
            REMOTEFILE_BS=$(echo "$REMOTEFILE" | tr '/' '\\')
            BASENAME=$(basename "$REMOTEFILE")
            smbclient "//$SERVER/$SHARE" -U "$AUTH" -c "get $REMOTEFILE_BS $BASENAME"
            echo "Downloaded: $BASENAME"
            exit 0
          fi

          FULLPATH="$${1:-}"

          if [ -z "$FULLPATH" ]; then
            smbclient -L "//$SERVER" -U "$AUTH" 2>&1 | grep -E '^\s+(Sharename|------|[A-Za-z])'
            exit 0
          fi

          SHARE="$${FULLPATH%%/*}"
          SUBDIR="$${FULLPATH#*/}"
          if [ "$SUBDIR" = "$SHARE" ]; then
            SUBDIR=""
          fi
          SUBDIR_BS=$(echo "$SUBDIR" | tr '/' '\\')

          if [ -n "$SUBDIR_BS" ]; then
            smbclient "//$SERVER/$SHARE" -U "$AUTH" -c "ls $SUBDIR_BS\\"
          else
            smbclient "//$SERVER/$SHARE" -U "$AUTH" -c "ls"
          fi

      - path: /usr/local/bin/sql-query
        permissions: '0755'
        content: |
          #!/usr/bin/env python3
          """Run a SQL query against the corporate MSSQL server.

          Usage:
            sql-query "SELECT @@SERVERNAME"
            sql-query -d REDACTED_DB "SELECT TOP 5 * FROM REDACTED_table"
            sql-query --list-databases
            sql-query --list-tables REDACTED_DB
          """
          import argparse, json, sys
          import pymssql

          CREDS_FILE = "/etc/sql/credentials.json"

          def load_creds():
              try:
                  with open(CREDS_FILE) as f:
                      return json.load(f)
              except FileNotFoundError:
                  print(f"ERROR: {CREDS_FILE} not found. Run: sudo fetch-sql-creds", file=sys.stderr)
                  sys.exit(1)

          def connect(creds, database=None):
              kw = dict(
                  server=creds["host"], port=int(creds["port"]),
                  user=creds["user"], password=creds["password"],
                  tds_version="7.0",
              )
              if database:
                  kw["database"] = database
              return pymssql.connect(**kw)

          def main():
              parser = argparse.ArgumentParser(description="Query corporate MSSQL")
              parser.add_argument("query", nargs="?", help="SQL query to execute")
              parser.add_argument("-d", "--database", default=None, help="Database name")
              parser.add_argument("--list-databases", action="store_true")
              parser.add_argument("--list-tables", metavar="DB", help="List tables in DB")
              args = parser.parse_args()

              creds = load_creds()

              if args.list_databases:
                  conn = connect(creds)
                  cur = conn.cursor()
                  cur.execute("SELECT name, state_desc FROM sys.databases ORDER BY name")
                  for row in cur:
                      print(f"  {row[0]:30s}  {row[1]}")
                  conn.close()
                  return

              if args.list_tables:
                  conn = connect(creds, args.list_tables)
                  cur = conn.cursor()
                  cur.execute("""
                      SELECT t.name, p.rows
                      FROM sys.tables t
                      JOIN sys.partitions p ON t.object_id = p.object_id AND p.index_id IN (0,1)
                      ORDER BY t.name
                  """)
                  for row in cur:
                      print(f"  {row[0]:50s}  {row[1]:>10,} rows")
                  conn.close()
                  return

              if not args.query:
                  parser.print_help()
                  sys.exit(1)

              conn = connect(creds, args.database)
              cur = conn.cursor()
              cur.execute(args.query)

              if cur.description:
                  cols = [d[0] for d in cur.description]
                  print("\t".join(cols))
                  print("\t".join(["-" * min(len(c), 30) for c in cols]))
                  for row in cur:
                      print("\t".join([str(v) for v in row]))

              conn.close()

          if __name__ == "__main__":
              main()

      - path: /usr/local/bin/vpn-configure
        permissions: '0755'
        content: |
          #!/bin/bash
          # Configure WireGuard site-to-site tunnel
          # Usage: sudo vpn-configure <remote_ip> <remote_subnet> <remote_wg_public_key> [remote_wg_port]
          set -euo pipefail
          if [ $# -lt 3 ]; then
            echo "Usage: vpn-configure <remote_ip> <remote_subnet> <remote_wg_public_key> [port]"
            echo "Our public key: $(cat /etc/wireguard/publickey)"
            exit 1
          fi
          REMOTE_IP="$1"; REMOTE_SUBNET="$2"; REMOTE_PUBKEY="$3"
          REMOTE_PORT="$${4:-${var.wg_port}}"
          PRIVATE_KEY=$(cat /etc/wireguard/privatekey)

          cat > /etc/wireguard/wg0.conf <<EOF
          [Interface]
          PrivateKey = $PRIVATE_KEY
          Address = ${var.wg_address}
          ListenPort = ${var.wg_port}
          PostUp = iptables -A FORWARD -i wg0 -j ACCEPT; iptables -A FORWARD -o wg0 -j ACCEPT; iptables -t nat -A POSTROUTING -o eth0 -s $REMOTE_SUBNET -j MASQUERADE
          PostDown = iptables -D FORWARD -i wg0 -j ACCEPT; iptables -D FORWARD -o wg0 -j ACCEPT; iptables -t nat -D POSTROUTING -o eth0 -s $REMOTE_SUBNET -j MASQUERADE

          [Peer]
          PublicKey = $REMOTE_PUBKEY
          Endpoint = $REMOTE_IP:$REMOTE_PORT
          AllowedIPs = $REMOTE_SUBNET
          PersistentKeepalive = 25
          EOF
          chmod 600 /etc/wireguard/wg0.conf
          wg-quick down wg0 2>/dev/null || true
          wg-quick up wg0
          echo "=== Tunnel active ===" && wg show wg0

      - path: /usr/local/bin/vpn-status
        permissions: '0755'
        content: |
          #!/bin/bash
          echo "=== WireGuard ==="
          wg show 2>/dev/null || echo "(not configured)"
          echo ""
          echo "Public key: $(cat /etc/wireguard/publickey 2>/dev/null || echo 'N/A')"
          echo "Public IP:  ${azurerm_public_ip.this.ip_address}"

      - path: /usr/local/bin/fetch-wg-key
        permissions: '0755'
        content: |
          #!/bin/bash
          # Fetch WireGuard private key from Key Vault, or generate ephemeral keypair
          set -euo pipefail
          VAULT_NAME="${var.key_vault_name}"
          WG_DIR="/etc/wireguard"

          TOKEN=$(curl -sf -H "Metadata:true" \
            "http://169.254.169.254/metadata/identity/oauth2/token?api-version=2018-02-01&resource=https%3A%2F%2Fvault.azure.net" \
            | jq -r '.access_token // empty' 2>/dev/null || true)

          if [ -n "$TOKEN" ] && [ "$TOKEN" != "null" ]; then
            WG_KEY=$(curl -sf -H "Authorization: Bearer $TOKEN" \
              "https://$VAULT_NAME.vault.azure.net/secrets/wg-private-key?api-version=7.4" \
              | jq -r '.value // empty' 2>/dev/null || true)

            if [ -n "$WG_KEY" ]; then
              echo "WireGuard private key loaded from Key Vault."
              echo "$WG_KEY" > "$WG_DIR/privatekey"
              chmod 600 "$WG_DIR/privatekey"
              echo "$WG_KEY" | wg pubkey > "$WG_DIR/publickey"
              echo "Public key: $(cat $WG_DIR/publickey)"
              exit 0
            fi
          fi

          echo "WARN: wg-private-key not in Key Vault. Generating ephemeral keypair."
          wg genkey | tee "$WG_DIR/privatekey" | wg pubkey > "$WG_DIR/publickey"
          chmod 600 "$WG_DIR/privatekey"
          echo "Public key: $(cat $WG_DIR/publickey)"
          echo "To persist: az keyvault secret set --vault-name $VAULT_NAME --name wg-private-key --value \"\$$(sudo cat $WG_DIR/privatekey)\""

      - path: /etc/sync-daemon/sentry.env
        permissions: '0600'
        content: |
          SENTRY_DSN=${var.sentry_dsn}
          SENTRY_ENVIRONMENT=${var.sentry_environment}
          SENTRY_TRACES_SAMPLE_RATE=${var.sentry_traces_sample_rate}
          SENTRY_BREADCRUMB_LEVEL=INFO
          SENTRY_EVENT_LEVEL=ERROR
          SENTRY_MACHINE_ROLE=vpn-gateway-sync

      # sync-daemon: systemd service definition
      - path: /etc/systemd/system/doc-sync.service
        content: |
          [Unit]
          Description=Corporate Document Sync Daemon
          After=network-online.target
          Wants=network-online.target

          [Service]
          Type=simple
          User=sync
          Group=sync
          WorkingDirectory=/opt/sync
          ExecStart=/opt/sync/venv/bin/python -m doc_sync.main
          Restart=on-failure
          RestartSec=30
          MemoryMax=512M
          EnvironmentFile=-/etc/sync-daemon/sentry.env
          Environment=STATE_DB_PATH=/opt/sync/state.db
          Environment=LOCK_FILE=/opt/sync/sync.lock
          Environment=SMB_MOUNT=/mnt/dms
          Environment=KEY_VAULT_NAME=${var.key_vault_name}
          Environment=BLOB_STORAGE_ACCOUNT=REDACTED_storage
          Environment=BLOB_CONTAINER=documents
          Environment=AZURE_SQL_SERVER=REDACTED.database.windows.net
          Environment=AZURE_SQL_DATABASE=datamanager
          Environment=POLL_INTERVAL_SECONDS=300
          Environment=PUSH_THRESHOLD_DOCS=50
          Environment=PUSH_THRESHOLD_AGE_MINUTES=15
          ProtectSystem=strict
          ReadWritePaths=/opt/sync /mnt/dms /tmp
          NoNewPrivileges=yes

          [Install]
          WantedBy=multi-user.target

      # SMB mount retry: waits for WireGuard, then mounts /mnt/dms
      - path: /etc/systemd/system/mnt-dms.service
        content: |
          [Unit]
          Description=Mount SMB share after WireGuard tunnel is up
          After=wg-quick@wg0.service
          Requires=wg-quick@wg0.service

          [Service]
          Type=oneshot
          RemainAfterExit=yes
          ExecStartPre=/bin/sleep 5
          ExecStart=/bin/mount /mnt/dms

          [Install]
          WantedBy=multi-user.target

      # sync-daemon: update helper (called by GH Actions deploy workflow)
      - path: /usr/local/bin/sync-update
        permissions: '0755'
        content: |
          #!/bin/bash
          # Fetch and deploy the latest sync-daemon code from pipeline storage.
          # Called by: az vm run-command invoke --command-id RunShellScript \
          #            --scripts "sync-update"
          set -euo pipefail

          INSTALL_DIR="/opt/sync"
          SERVICE_NAME="doc-sync"
          SYNC_USER="sync"
          TARBALL="/tmp/sync-daemon.tar.gz"
          STORAGE_ACCOUNT="stREDACTEDpipelinedev"
          CONTAINER="sync-daemon"
          BLOB="sync-daemon-latest.tar.gz"

          echo "=== sync-update: deploying latest sync-daemon ==="

          # Download tarball from blob storage via managed identity
          TOKEN=$(curl -sf -H "Metadata:true" \
            "http://169.254.169.254/metadata/identity/oauth2/token?api-version=2019-08-01&resource=https%3A%2F%2Fstorage.azure.com%2F" \
            | jq -r '.access_token')

          curl -sf -o "$TARBALL" \
            -H "Authorization: Bearer $TOKEN" \
            -H "x-ms-version: 2020-04-08" \
            "https://$STORAGE_ACCOUNT.blob.core.windows.net/$CONTAINER/$BLOB"

          # Stop service
          systemctl stop "$SERVICE_NAME" 2>/dev/null || true

          # Extract (tarball root = sync-daemon/ containing doc_sync/, requirements.txt, etc.)
          mkdir -p "$INSTALL_DIR"
          tar xzf "$TARBALL" -C "$INSTALL_DIR" --strip-components=1

          # Install/update dependencies
          "$INSTALL_DIR/venv/bin/pip" install --quiet --upgrade pip
          "$INSTALL_DIR/venv/bin/pip" install --quiet -r "$INSTALL_DIR/requirements.txt"

          # Ensure sync group exists (Ubuntu's built-in sync user has gid=nogroup)
          getent group "$SYNC_USER" >/dev/null 2>&1 || groupadd --system "$SYNC_USER"

          # Fix permissions
          chown -R "$SYNC_USER:$SYNC_USER" "$INSTALL_DIR"
          chmod 750 "$INSTALL_DIR"

          # Install systemd unit files
          cp "$INSTALL_DIR/doc-sync.service" /etc/systemd/system/doc-sync.service
          cp "$INSTALL_DIR/doc-sync-reconcile.service" /etc/systemd/system/doc-sync-reconcile.service
          cp "$INSTALL_DIR/doc-sync-reconcile.timer" /etc/systemd/system/doc-sync-reconcile.timer
          systemctl daemon-reload

          # Disable continuous daemon, enable daily reconciliation timer
          systemctl disable --now doc-sync 2>/dev/null || true
          systemctl enable --now doc-sync-reconcile.timer

          rm -f "$TARBALL"
          echo "=== sync-update complete ==="
          systemctl list-timers doc-sync-reconcile.timer --no-pager

      # sync-daemon: status helper
      - path: /usr/local/bin/sync-status
        permissions: '0755'
        content: |
          #!/bin/bash
          echo "=== doc-sync reconciliation timer ==="
          systemctl list-timers doc-sync-reconcile.timer --no-pager 2>/dev/null || echo "(timer not installed)"
          echo ""
          echo "=== Last reconciliation run ==="
          systemctl status doc-sync-reconcile --no-pager --lines=10 2>/dev/null || echo "(not run yet)"
          echo ""
          echo "=== Recent sync log ==="
          sqlite3 /opt/sync/state.db \
            "SELECT id, started_at, phase, docs_polled, docs_pushed, blobs_copied, status FROM sync_log ORDER BY id DESC LIMIT 10" \
            2>/dev/null || echo "(no state.db yet)"
          echo ""
          echo "=== Pending changes ==="
          sqlite3 /opt/sync/state.db \
            "SELECT COUNT(*) || ' pending' FROM pending_changes WHERE meta_synced = 0" \
            2>/dev/null || echo "(none)"
          echo ""
          echo "=== Watermarks ==="
          sqlite3 /opt/sync/state.db \
            "SELECT key, value, updated_at FROM sync_state" \
            2>/dev/null || echo "(not initialized)"

    runcmd:
      - sysctl --system
      # WireGuard setup
      - mkdir -p /etc/wireguard && chmod 700 /etc/wireguard
      # Wait for Key Vault RBAC to propagate
      - |
        echo "Waiting for Key Vault access (RBAC propagation)..."
        for attempt in $(seq 1 30); do
          TOKEN=$(curl -sf -H "Metadata:true" \
            "http://169.254.169.254/metadata/identity/oauth2/token?api-version=2018-02-01&resource=https%3A%2F%2Fvault.azure.net" \
            | jq -r '.access_token // empty' 2>/dev/null || true)
          if [ -n "$TOKEN" ] && [ "$TOKEN" != "null" ]; then
            if curl -sf -H "Authorization: Bearer $TOKEN" \
              "https://${var.key_vault_name}.vault.azure.net/secrets?api-version=7.4" > /dev/null 2>&1; then
              echo "Key Vault access ready (attempt $attempt)"
              break
            fi
          fi
          echo "  attempt $attempt/30 — waiting 10s..."
          sleep 10
        done
      # Fetch WireGuard private key from Key Vault (or generate ephemeral)
      - /usr/local/bin/fetch-wg-key
      # Write WireGuard config
      - |
        cat > /etc/wireguard/wg0.conf <<WGEOF
        [Interface]
        PrivateKey = $(cat /etc/wireguard/privatekey)
        Address = ${var.wg_address}
        ListenPort = ${var.wg_port}
%{if var.remote_wg_public_key != "" && var.remote_gateway_ip != "" && length(var.remote_subnets) > 0~}
        PostUp = iptables -A FORWARD -i wg0 -j ACCEPT; iptables -A FORWARD -o wg0 -j ACCEPT${join("", [for s in var.remote_subnets : format("; iptables -t nat -A POSTROUTING -o eth0 -s %s -j MASQUERADE", s)])}
        PostDown = iptables -D FORWARD -i wg0 -j ACCEPT; iptables -D FORWARD -o wg0 -j ACCEPT${join("", [for s in var.remote_subnets : format("; iptables -t nat -D POSTROUTING -o eth0 -s %s -j MASQUERADE", s)])}

        [Peer]
        PublicKey = ${var.remote_wg_public_key}
        Endpoint = ${var.remote_gateway_ip}:${var.wg_port}
        AllowedIPs = ${join(", ", var.remote_subnets)}
        PersistentKeepalive = 25
%{endif~}
        WGEOF
        chmod 600 /etc/wireguard/wg0.conf
      - systemctl enable wg-quick@wg0
%{if var.remote_wg_public_key != "" && var.remote_gateway_ip != "" && length(var.remote_subnets) > 0~}
      - wg-quick up wg0 && echo "=== WireGuard tunnel active ===" && wg show wg0
%{endif~}
      - echo "===== WIREGUARD PUBLIC KEY =====" && cat /etc/wireguard/publickey && echo "====="
      # Fetch credentials from Key Vault
%{if var.enable_openvpn~}
      - /usr/local/bin/fetch-ovpn || echo "WARN - OpenVPN config fetch skipped"
%{endif~}
      - |
        /usr/local/bin/fetch-sql-creds || echo "WARN - SQL credential fetch skipped"
      - |
        /usr/local/bin/fetch-smb-creds || echo "WARN - SMB credential fetch skipped"
%{if var.enable_openvpn~}
      # Start OpenVPN if config was fetched
      - |
        if [ -f /etc/openvpn/client.ovpn ]; then
          tmux new-session -d -s openvpn "openvpn --config /etc/openvpn/client.ovpn --hand-window 120 --auth-retry interact --connect-retry 30 2>&1 | tee /var/log/openvpn-client.log; echo 'OpenVPN exited.'; read"
          echo "OpenVPN started — approve MFA push on your phone"
        else
          echo "WARN: OpenVPN auto-connect skipped (ovpn config not available)"
        fi
%{endif~}
      # Bootstrap sync-daemon: ODBC driver, user, venv, SMB mount
      - |
        echo "=== Bootstrap sync-daemon ==="
        # ODBC Driver 18 for SQL Server
        if ! odbcinst -q -d 2>/dev/null | grep -q "ODBC Driver 18"; then
          curl -fsSL https://packages.microsoft.com/keys/microsoft.asc | gpg --dearmor -o /usr/share/keyrings/microsoft-prod.gpg
          . /etc/os-release
          echo "deb [signed-by=/usr/share/keyrings/microsoft-prod.gpg] https://packages.microsoft.com/ubuntu/$VERSION_ID/prod $VERSION_CODENAME main" \
            > /etc/apt/sources.list.d/mssql-release.list
          apt-get update -qq
          ACCEPT_EULA=Y apt-get install -y -qq msodbcsql18
          echo "ODBC Driver 18 installed"
        else
          echo "ODBC Driver 18 already present"
        fi
      - |
        # Create sync group + user (Ubuntu has a built-in 'sync' user uid=4
        # with gid=nogroup — we must create a proper group for it)
        getent group sync >/dev/null 2>&1 || groupadd --system sync
        if id -u sync &>/dev/null; then
          usermod -g sync sync
        else
          useradd --system --home-dir /opt/sync --shell /usr/sbin/nologin -g sync sync
        fi
        mkdir -p /opt/sync
        chown sync:sync /opt/sync
        chmod 750 /opt/sync
      - |
        # Python venv (created once, updated by deploy workflow)
        if [ ! -d /opt/sync/venv ]; then
          python3 -m venv /opt/sync/venv
          /opt/sync/venv/bin/pip install --quiet --upgrade pip
          echo "Python venv created at /opt/sync/venv"
        fi
        chown -R sync:sync /opt/sync/venv
      - |
        # SMB CIFS mount for DMS ContentStore
        mkdir -p /mnt/dms
        if ! grep -q '/mnt/dms' /etc/fstab; then
          if [ -f /etc/smb/credentials ]; then
            echo "//REDACTED-CORP-IP/DMS /mnt/dms cifs credentials=/etc/smb/credentials,uid=sync,gid=sync,ro,vers=3.0,nofail 0 0" >> /etc/fstab
            mount /mnt/dms 2>/dev/null && echo "SMB mounted" || echo "WARN: SMB mount deferred (VPN not up yet)"
          else
            echo "WARN: /etc/smb/credentials not found — SMB mount deferred"
          fi
        fi
      - |
        # Enable systemd timer (code deployed later by GH Actions workflow)
        systemctl daemon-reload
        systemctl enable doc-sync-reconcile.timer 2>/dev/null || true
        systemctl enable mnt-dms.service 2>/dev/null || true
        echo "=== sync-daemon bootstrap complete ==="
        echo "Deploy code with: sync-update (or GitHub Actions workflow)"
  CLOUDINIT
}

#-------------------------------------------------------------------------------
# Virtual Machine (Ubuntu 24.04 LTS)
#-------------------------------------------------------------------------------
resource "azurerm_linux_virtual_machine" "this" {
  name                = var.name
  resource_group_name = var.resource_group_name
  location            = var.location
  size                = var.vm_size
  admin_username      = var.admin_username

  network_interface_ids = [azurerm_network_interface.this.id]

  admin_ssh_key {
    username   = var.admin_username
    public_key = var.ssh_public_key
  }

  identity {
    type = "SystemAssigned"
  }

  os_disk {
    name                 = "osdisk-${var.name}"
    caching              = "ReadWrite"
    storage_account_type = "Standard_LRS"
    disk_size_gb         = 30
  }

  source_image_reference {
    publisher = "Canonical"
    offer     = "ubuntu-24_04-lts"
    sku       = "server"
    version   = "latest"
  }

  custom_data = base64encode(local.cloud_init)

  # cloud-init only runs on first boot — changing it should not recreate the VM.
  # The sync-update script (called by the deploy workflow) handles code updates.
  lifecycle {
    ignore_changes = [custom_data]
  }

  tags = var.tags
}
