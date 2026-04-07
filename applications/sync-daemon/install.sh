#!/usr/bin/env bash
# Deploy the sync-daemon code to the VPN gateway VM.
# Called by the GitHub Actions workflow via `az vm run-command`.
# Expects the code tarball to already be at /tmp/sync-daemon.tar.gz.
#
# Bootstrap (system packages, ODBC, user, venv, fstab) is handled by
# cloud-init in the VPN gateway Terraform module — NOT this script.
#
# Usage:
#   sudo bash install.sh            # deploy from tarball
#   sudo bash install.sh --status   # show service status
set -euo pipefail

INSTALL_DIR="/opt/sync"
SERVICE_NAME="doc-sync"
SYNC_USER="sync"
TARBALL="/tmp/sync-daemon.tar.gz"

if [ "${1:-}" = "--status" ]; then
    systemctl status "$SERVICE_NAME" --no-pager 2>/dev/null || echo "Service not running"
    echo ""
    echo "Last 5 sync log entries:"
    sqlite3 "$INSTALL_DIR/state.db" "SELECT id, started_at, phase, docs_polled, docs_pushed, status FROM sync_log ORDER BY id DESC LIMIT 5" 2>/dev/null || echo "(no state.db yet)"
    exit 0
fi

echo "=== Deploying sync-daemon ==="

if [ ! -f "$TARBALL" ]; then
    echo "ERROR: Tarball not found at $TARBALL"
    echo "This script expects the GitHub Actions workflow to place the tarball first."
    exit 1
fi

# Stop service if running
systemctl stop "$SERVICE_NAME" 2>/dev/null || true

# Extract code (overwrite existing)
echo "[1/4] Extracting code..."
mkdir -p "$INSTALL_DIR"
tar xzf "$TARBALL" -C "$INSTALL_DIR" --strip-components=1

# Install/update pip dependencies
echo "[2/4] Installing Python dependencies..."
"$INSTALL_DIR/venv/bin/pip" install --quiet --upgrade pip
"$INSTALL_DIR/venv/bin/pip" install --quiet -r "$INSTALL_DIR/requirements.txt"

# Update systemd service file
echo "[3/4] Updating systemd service..."
cp "$INSTALL_DIR/doc-sync.service" "/etc/systemd/system/${SERVICE_NAME}.service"
systemctl daemon-reload

# Fix permissions and restart
echo "[4/4] Setting permissions and restarting..."
chown -R "$SYNC_USER:$SYNC_USER" "$INSTALL_DIR"
chmod 750 "$INSTALL_DIR"
systemctl start "$SERVICE_NAME"

# Clean up tarball
rm -f "$TARBALL"

echo ""
echo "=== Deploy complete ==="
systemctl status "$SERVICE_NAME" --no-pager --lines=5
