"""Azure Storage Queue client for the extraction pipeline.

Uses DefaultAzureCredential for authentication (managed identity in
Azure, az login locally).
"""

import logging
import os

from azure.identity import DefaultAzureCredential
from azure.storage.queue import QueueClient, QueueMessage

logger = logging.getLogger(__name__)


class ExtractionQueueClient:
    """Thin wrapper around Azure Storage Queue SDK."""

    def __init__(self) -> None:
        account_name = os.environ["QUEUE_STORAGE_ACCOUNT_NAME"]
        queue_name = os.environ.get("QUEUE_NAME", "extraction-tasks")

        self._client = QueueClient(
            account_url=f"https://{account_name}.queue.core.windows.net",
            queue_name=queue_name,
            credential=DefaultAzureCredential(),
        )

    def receive_messages(
        self,
        max_messages: int = 4,
        visibility_timeout: int = 300,
    ) -> list[QueueMessage]:
        """Receive messages from the queue."""
        return list(
            self._client.receive_messages(
                messages_per_page=max_messages,
                visibility_timeout=visibility_timeout,
                max_messages=max_messages,
            )
        )

    def delete_message(self, message: QueueMessage) -> None:
        """Delete a successfully processed message."""
        self._client.delete_message(message)

    def renew_message_visibility(
        self,
        message: QueueMessage,
        visibility_timeout: int,
    ) -> QueueMessage:
        """Extend message invisibility while long-running work is still active."""
        message_id = getattr(message, "id", None) or getattr(message, "message_id", None)
        pop_receipt = getattr(message, "pop_receipt", None)
        if not message_id or not pop_receipt:
            return message

        updated = self._client.update_message(
            message=message_id,
            pop_receipt=pop_receipt,
            visibility_timeout=visibility_timeout,
        )
        new_pop_receipt = getattr(updated, "pop_receipt", None)
        if new_pop_receipt:
            try:
                message.pop_receipt = new_pop_receipt
            except Exception:
                pass
        return message

    def send_message(self, content: str) -> None:
        """Send a message to the queue."""
        self._client.send_message(content)
