"""Text extraction via Elastic data extraction service (Tika sidecar).

Sends binary document content to the sidecar and returns extracted
text and metadata.
"""

import logging
import os
import time

import httpx

logger = logging.getLogger(__name__)

TIKA_ENDPOINT = os.environ.get("TIKA_ENDPOINT", "http://localhost:8090")
TIKA_TIMEOUT = int(os.environ.get("TIKA_TIMEOUT", "300"))
TIKA_STARTUP_TIMEOUT = int(os.environ.get("TIKA_STARTUP_TIMEOUT", "120"))
CONCURRENT_WORKERS = int(os.environ.get("CONCURRENT_WORKERS", "4"))

# Persistent HTTP client for Tika — reuses TCP connections across requests
_tika_client = httpx.Client(
    base_url=TIKA_ENDPOINT,
    timeout=TIKA_TIMEOUT,
    limits=httpx.Limits(
        max_connections=CONCURRENT_WORKERS,
        max_keepalive_connections=CONCURRENT_WORKERS,
    ),
)


def wait_for_tika() -> None:
    """Block until the Tika sidecar is ready, or raise after timeout."""
    url = f"{TIKA_ENDPOINT}/extract_text/"
    deadline = time.monotonic() + TIKA_STARTUP_TIMEOUT
    attempt = 0
    while time.monotonic() < deadline:
        attempt += 1
        try:
            resp = httpx.get(url, timeout=5)
            if resp.status_code >= 500:
                # 502/503 means the reverse proxy is up but Tika isn't ready yet
                logger.debug("Tika not ready (status %d), attempt %d", resp.status_code, attempt)
            else:
                # Any non-5xx response (even 405 Method Not Allowed) means Tika is up
                logger.info("Tika ready after %d attempt(s) (status %d)", attempt, resp.status_code)
                return
        except httpx.ConnectError:
            pass
        except httpx.HTTPError:
            # Server responded but with a transport error — still means it's up
            logger.info("Tika ready after %d attempt(s)", attempt)
            return
        time.sleep(2)
    raise RuntimeError(f"Tika sidecar not ready after {TIKA_STARTUP_TIMEOUT}s")


def extract_text(blob_bytes: bytes) -> tuple[str, dict]:
    """Send document bytes to Tika and return (text, metadata).

    Args:
        blob_bytes: Raw document bytes (PDF, DOCX, etc.)

    Returns:
        Tuple of (extracted_text, metadata_dict).
    """
    response = _tika_client.put(
        "/extract_text/",
        content=blob_bytes,
        headers={"Content-Type": "application/octet-stream"},
    )
    response.raise_for_status()

    data = response.json()
    text = (data.get("extracted_text", "") or "").strip()
    meta = data.get("_meta", {})

    return text, meta
