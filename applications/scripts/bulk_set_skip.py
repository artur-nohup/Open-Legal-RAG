"""
Bulk set indx_delete=true on all blobs in <storage-account>/documents.

One-time migration script to mark all existing blobs for soft-delete from the
Azure AI Search index.  The data source's soft-delete policy will cause the
indexer to remove the corresponding documents from the index when it sees
indx_delete=true in blob metadata.

Usage:
    python applications/scripts/bulk_set_skip.py

Prerequisites:
    - Your local IP must be in the storage account firewall allowlist
    - You must be logged in via az login (DefaultAzureCredential)
"""

import asyncio
import logging
import sys

from azure.identity.aio import DefaultAzureCredential
from azure.storage.blob.aio import ContainerClient

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger(__name__)

# Suppress verbose Azure SDK HTTP logging
logging.getLogger("azure").setLevel(logging.WARNING)

ACCOUNT_URL = "https://REDACTED.blob.core.windows.net"
CONTAINER_NAME = "documents"
MAX_CONCURRENCY = 500


async def update_blob(
    container_client: ContainerClient,
    blob_name: str,
    semaphore: asyncio.Semaphore,
) -> bool:
    """Set indx_delete=true on a single blob. Returns True if updated."""
    async with semaphore:
        blob_client = container_client.get_blob_client(blob_name)
        props = await blob_client.get_blob_properties()
        metadata = dict(props.metadata) if props.metadata else {}

        already_correct = (
            metadata.get("indx_delete") == "true"
            and "AzureSearch_Skip" not in metadata
            and "ShouldIndex" not in metadata
        )
        if already_correct:
            return False

        metadata["indx_delete"] = "true"
        metadata.pop("AzureSearch_Skip", None)
        metadata.pop("ShouldIndex", None)
        await blob_client.set_blob_metadata(metadata)
        return True


async def main() -> None:
    async with DefaultAzureCredential() as credential:
        container_client = ContainerClient(
            account_url=ACCOUNT_URL,
            container_name=CONTAINER_NAME,
            credential=credential,
        )

        logger.info("Listing blobs in %s/%s ...", ACCOUNT_URL, CONTAINER_NAME)
        blobs = [b.name async for b in container_client.list_blobs()]
        total = len(blobs)
        logger.info("Found %d blobs", total)

        semaphore = asyncio.Semaphore(MAX_CONCURRENCY)
        updated = 0
        skipped = 0
        errors = 0
        processed = 0

        async def process_blob(blob_name: str) -> None:
            nonlocal updated, skipped, errors, processed
            try:
                result = await update_blob(container_client, blob_name, semaphore)
                if result:
                    updated += 1
                else:
                    skipped += 1
            except Exception:
                errors += 1
                logger.exception("Failed to update %s", blob_name)

            processed += 1
            if processed % 1000 == 0:
                logger.info(
                    "Progress: %d/%d (updated=%d, skipped=%d, errors=%d)",
                    processed, total, updated, skipped, errors,
                )

        await asyncio.gather(*(process_blob(name) for name in blobs))

        logger.info(
            "Done. total=%d, updated=%d, skipped=%d, errors=%d",
            total, updated, skipped, errors,
        )

        await container_client.close()


if __name__ == "__main__":
    asyncio.run(main())
