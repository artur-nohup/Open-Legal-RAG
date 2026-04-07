"""Configuration from environment variables and Azure Key Vault."""

import json
import logging
import os
import urllib.request

logger = logging.getLogger(__name__)


def _get_imds_token(resource: str = "https://vault.azure.net") -> str:
    """Fetch managed identity token from Azure IMDS."""
    url = (
        "http://169.254.169.254/metadata/identity/oauth2/token"
        f"?api-version=2019-08-01&resource={resource}"
    )
    req = urllib.request.Request(url, headers={"Metadata": "true"})
    with urllib.request.urlopen(req, timeout=5) as resp:
        return json.loads(resp.read())["access_token"]


def _get_kv_secret(vault_name: str, secret_name: str, token: str) -> str:
    """Fetch a secret from Azure Key Vault."""
    url = f"https://{vault_name}.vault.azure.net/secrets/{secret_name}?api-version=7.4"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read())["value"]


class Config:
    """Daemon configuration loaded from env vars + Key Vault."""

    def __init__(self):
        self.key_vault_name = os.environ.get("KEY_VAULT_NAME", "REDACTED")
        self.state_db_path = os.environ.get("STATE_DB_PATH", "/opt/sync/state.db")
        self.poll_interval = int(os.environ.get("POLL_INTERVAL_SECONDS", "300"))
        self.push_threshold_docs = int(os.environ.get("PUSH_THRESHOLD_DOCS", "50"))
        self.push_threshold_age_minutes = int(os.environ.get("PUSH_THRESHOLD_AGE_MINUTES", "15"))
        self.batch_size = int(os.environ.get("BATCH_SIZE", "500"))
        self.dry_run = os.environ.get("DRY_RUN", "").lower() in ("1", "true", "yes")
        self.enable_sync_rules = os.environ.get("ENABLE_SYNC_RULES", "").lower() in ("1", "true", "yes")
        self.lock_file = os.environ.get("LOCK_FILE", "/opt/sync/sync.lock")

        # Blob storage
        self.blob_storage_account = os.environ.get("BLOB_STORAGE_ACCOUNT", "REDACTED")
        self.blob_container = os.environ.get("BLOB_CONTAINER", "documents")

        # ContentStore SMB mount
        self.smb_mount = os.environ.get("SMB_MOUNT", "/mnt/dms")
        self.smb_share = os.environ.get("SMB_SHARE", "//REDACTED/DMS/ContentStore")
        self.smb_credentials_file = os.environ.get("SMB_CREDENTIALS_FILE", "/etc/smb/credentials")

        # Azure SQL (managed identity — no password)
        self.azure_sql_server = os.environ.get("AZURE_SQL_SERVER", "REDACTED.database.windows.net")
        self.azure_sql_database = os.environ.get("AZURE_SQL_DATABASE", "datamanager")

        # Corporate SQL credentials (loaded from Key Vault)
        self.corp_sql_host = None
        self.corp_sql_port = None
        self.corp_sql_user = None
        self.corp_sql_password = None
        self.corp_sql_database = os.environ.get("CORP_SQL_DATABASE", "REDACTED")

    def load_secrets(self):
        """Load secrets from Azure Key Vault via managed identity."""
        logger.info("Loading secrets from Key Vault '%s'", self.key_vault_name)
        token = _get_imds_token()
        self.corp_sql_host = _get_kv_secret(self.key_vault_name, "sql-corp-host", token)
        self.corp_sql_port = int(_get_kv_secret(self.key_vault_name, "sql-corp-port", token))
        self.corp_sql_user = _get_kv_secret(self.key_vault_name, "sql-corp-user", token)
        self.corp_sql_password = _get_kv_secret(self.key_vault_name, "sql-corp-password", token)
        logger.info("Secrets loaded (corp SQL: %s:%d)", self.corp_sql_host, self.corp_sql_port)
