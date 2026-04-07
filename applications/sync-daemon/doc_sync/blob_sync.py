"""SMB -> Azure Blob transfer with dedup.

Transfer flow per file:
1. Read from SMB mount (ContentStore is mounted at config.smb_mount)
2. blob_client.exists() check (~5ms) — skip if already uploaded
3. blob_client.upload_blob() (~0.02s via private endpoint)
4. Set blob metadata (DocumentID, Version, Filename, etc.)
"""

import json
import logging
import os
import re
import signal
from typing import Optional, Union

from azure.identity import ManagedIdentityCredential
from azure.storage.blob import BlobServiceClient

from .config import Config
from .content_store import content_store_path

logger = logging.getLogger(__name__)


def _sanitize_filename(name: str, max_len: int = 80) -> str:
    """Match PowerShell ConvertTo-SafeFilename from migration config.ps1."""
    if not name or not name.strip():
        return "unnamed"
    safe = re.sub(r'[<>:"/\\|?*]', "_", name)
    safe = re.sub(r"\s+", "_", safe)
    safe = re.sub(r"_+", "_", safe)
    return safe[:max_len].strip("_") or "unnamed"


def _to_azure_metadata_value(value: str, max_len: int = 200) -> str:
    """Match PowerShell ConvertTo-AzureMetadataValue from migration config.ps1."""
    if not value or not value.strip():
        return "none"
    replacements = {
        "\u00e4": "ae", "\u00f6": "oe", "\u00fc": "ue", "\u00df": "ss",
        "\u00c4": "Ae", "\u00d6": "Oe", "\u00dc": "Ue",
    }
    ascii_val = value
    for src, dst in replacements.items():
        ascii_val = ascii_val.replace(src, dst)
    ascii_val = re.sub(r"[^\x20-\x7E]", "_", ascii_val)
    ascii_val = re.sub(r'[<>:"/\\|?*\s]', "_", ascii_val)
    ascii_val = re.sub(r"_+", "_", ascii_val)
    return ascii_val[:max_len].strip("_") or "none"


def make_blob_name(doc_id: int, version: int, filename: str, extension: str) -> str:
    """Generate blob name matching PowerShell Get-BlobName from migration config.ps1."""
    ext = (extension or "").lstrip(".").lower() or "bin"

    base_name = filename or "unnamed"
    # Strip extension from filename if it matches
    match = re.search(r"\.([^.]+)$", base_name)
    if match and match.group(1).lower() == ext:
        base_name = base_name[: base_name.rfind(".")]

    safe_name = _sanitize_filename(base_name, max_len=80)
    return f"{doc_id}_v{version}_{safe_name}.{ext}"


def make_row_key(doc_id: int, doc_version: int) -> str:
    """Generate row_key matching migration convention."""
    return f"{doc_id}_v{doc_version}"


def make_partition_key(doc_id: int) -> str:
    """Generate partition_key matching migration convention."""
    return f"DOC_{str(doc_id).zfill(14)[:10]}"


class BlobSyncer:
    """Handles blob uploads from ContentStore to Azure Blob Storage."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        credential = ManagedIdentityCredential()
        self.blob_service = BlobServiceClient(
            account_url=f"https://{cfg.blob_storage_account}.blob.core.windows.net",
            credential=credential,
        )
        self.container_client = self.blob_service.get_container_client(cfg.blob_container)

    def check_smb_mount(self, timeout: int = 10) -> bool:
        """Verify the SMB mount is responsive before starting blob sync.

        Uses SIGALRM to bound os.statvfs, which can hang indefinitely on a
        stale CIFS mount.  Returns True if the mount is healthy.
        """
        mount_path = os.path.join(self.cfg.smb_mount, "ContentStore")

        def _alarm_handler(signum, frame):
            raise TimeoutError("SMB mount check timed out")

        old_handler = signal.signal(signal.SIGALRM, _alarm_handler)
        try:
            signal.alarm(timeout)
            os.statvfs(mount_path)
            signal.alarm(0)
            return True
        except TimeoutError:
            logger.error("SMB mount not responsive at %s (timed out after %ds)",
                         mount_path, timeout)
            return False
        except OSError as e:
            signal.alarm(0)
            logger.error("SMB mount check failed at %s: %s", mount_path, e)
            return False
        finally:
            signal.signal(signal.SIGALRM, old_handler)

    def sync_blob(self, doc_id: int, doc_version: int, content_id: int,
                  metadata: dict, force_check: bool = False,
                  ) -> Union[tuple[str, int], str, None]:
        """Upload a single file from ContentStore to Azure Blob.

        Args:
            force_check: When True and blob already exists, compare file sizes
                and re-upload if they differ (for stale metadata / possible
                in-place file replacement).

        Returns:
            (blob_name, file_size) tuple on success or size-verified skip
            "FILE_MISSING" if the ContentStore file doesn't exist (permanent)
            None on transient error (will be retried)
        """
        filename = metadata.get("filename") or "unnamed"
        extension = metadata.get("extension") or "bin"
        blob_name = make_blob_name(doc_id, doc_version, filename, extension)

        blob_client = self.container_client.get_blob_client(blob_name)

        # Resolve ContentStore path (needed for both size check and upload)
        source_path = content_store_path(
            os.path.join(self.cfg.smb_mount, "ContentStore"),
            content_id,
        )

        # Check if blob already exists
        if blob_client.exists():
            if not force_check:
                logger.debug("Blob already exists, skipping: %s", blob_name)
                return (blob_name, None)

            # Size comparison: stat the local file and compare with blob
            if not os.path.isfile(source_path):
                logger.debug("Blob exists, local file missing, skipping: %s", blob_name)
                return (blob_name, None)

            local_size = os.path.getsize(source_path)
            blob_props = blob_client.get_blob_properties()
            remote_size = blob_props.size

            if local_size == remote_size:
                logger.debug("Blob exists, size matches (%d bytes), skipping: %s",
                             local_size, blob_name)
                return (blob_name, None)

            logger.info("Size mismatch for %s: local=%d, remote=%d — re-uploading",
                        blob_name, local_size, remote_size)
            # Fall through to upload

        elif not os.path.isfile(source_path):
            logger.warning("ContentStore file missing: %s (doc=%d, content_id=%d)",
                           source_path, doc_id, content_id)
            return "FILE_MISSING"

        # Capture file size (free — same inode as the isfile/getsize check above)
        file_size = os.path.getsize(source_path)

        # Upload from ContentStore mount (with SIGALRM timeout for SMB hangs)
        def _alarm_handler(signum, frame):
            raise TimeoutError("SMB file read timed out")

        old_handler = signal.signal(signal.SIGALRM, _alarm_handler)
        try:
            signal.alarm(30)  # 30s timeout for read + upload
            with open(source_path, "rb") as f:
                blob_client.upload_blob(f, overwrite=True)
            signal.alarm(0)
        except TimeoutError:
            signal.alarm(0)
            logger.error("File read/upload timed out for %s (doc=%d)", source_path, doc_id)
            return None  # transient — will be retried
        except Exception:
            signal.alarm(0)
            logger.exception("Failed to upload blob %s (doc=%d)", blob_name, doc_id)
            return None
        finally:
            signal.signal(signal.SIGALRM, old_handler)

        # Set blob metadata (this doesn't read from SMB, so no timeout needed)
        try:
            blob_metadata = {
                "DocumentID": str(doc_id),
                "Version": str(doc_version),
                "OriginalFilename": _to_azure_metadata_value(filename),
                "Extension": extension.lstrip(".").lower(),
                "ContentID": str(content_id),
            }
            blob_client.set_blob_metadata(blob_metadata)
            logger.debug("Uploaded blob: %s (%d bytes)", blob_name, file_size)
            return (blob_name, file_size)

        except Exception:
            logger.exception("Failed to set metadata for blob %s (doc=%d)", blob_name, doc_id)
            return None

    def sync_batch(self, pending_rows: list[dict]) -> tuple[int, int]:
        """Sync a batch of blobs. Returns (success_count, error_count)."""
        success = 0
        errors = 0
        for row in pending_rows:
            meta = json.loads(row["metadata_json"])
            result = self.sync_blob(
                doc_id=row["doc_id"],
                doc_version=row["doc_version"],
                content_id=row["content_id"],
                metadata=meta,
            )
            if result is not None:
                success += 1
            else:
                errors += 1
        return success, errors
