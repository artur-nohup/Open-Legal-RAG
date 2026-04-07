"""Adaptive rate limiter for Azure OpenAI API calls.

Reads ``x-ratelimit-remaining-tokens`` and ``x-ratelimit-remaining-requests``
from every API response and paces ``acquire()`` calls accordingly.  When a
peer worker consumes tokens the ``remaining`` value drops faster, causing
both workers to slow down naturally -- no shared state required.

The only configuration knob is the ``RATE_LIMIT_ENABLED`` env var (kill
switch, defaults to ``true``).

Usage::

    limiter = AdaptiveRateLimiter()

    # Before each API call
    limiter.acquire(estimated_tokens)

    # After a successful response (with raw httpx response)
    limiter.record_response(raw_response.headers, parsed.usage)

    # On a 429 RateLimitError
    limiter.record_429(retry_after_seconds)
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time

import sentry_sdk

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_DURATION_RE = re.compile(
    r"(?:(\d+)h)?(?:(\d+)m(?!s))?(?:(\d+(?:\.\d+)?)s)?(?:(\d+)ms)?",
)


def _parse_reset_duration(value: str) -> float:
    """Parse Azure's reset duration string into seconds.

    Handles formats like ``"6s"``, ``"1m30s"``, ``"500ms"``, ``"1h2m3s"``.
    Returns 0.0 on parse failure.
    """
    if not value:
        return 0.0
    m = _DURATION_RE.fullmatch(value.strip())
    if not m:
        return 0.0
    hours = int(m.group(1) or 0)
    minutes = int(m.group(2) or 0)
    seconds = float(m.group(3) or 0)
    millis = int(m.group(4) or 0)
    return hours * 3600 + minutes * 60 + seconds + millis / 1000.0


def extract_headers(headers) -> dict:
    """Extract rate-limit headers from an httpx response headers object.

    Returns a dict with parsed numeric values.  Missing headers are omitted.
    """
    result = {}
    _header_map = {
        "x-ratelimit-remaining-tokens": ("remaining_tokens", int),
        "x-ratelimit-remaining-requests": ("remaining_requests", int),
        "x-ratelimit-limit-tokens": ("limit_tokens", int),
        "x-ratelimit-limit-requests": ("limit_requests", int),
        "x-ratelimit-reset-tokens": ("reset_tokens_duration", _parse_reset_duration),
        "x-ratelimit-reset-requests": ("reset_requests_duration", _parse_reset_duration),
    }
    for header_name, (key, converter) in _header_map.items():
        raw = headers.get(header_name)
        if raw is not None:
            try:
                result[key] = converter(raw)
            except (ValueError, TypeError):
                pass
    return result


def estimate_tokens(text: str, completion_estimate: int = 0) -> int:
    """Rough token estimate: chars/4 + completion estimate + 10% buffer."""
    prompt_tokens = max(1, len(text) // 4)
    total = prompt_tokens + completion_estimate
    return int(total * 1.1)


# ---------------------------------------------------------------------------
# Tags helper (matches pipeline_worker.py convention)
# ---------------------------------------------------------------------------

def _base_tags() -> dict[str, str]:
    return {
        "container.name": os.environ.get("CONTAINER_APP_NAME", "unknown"),
        "container.replica": os.environ.get("CONTAINER_APP_REPLICA_NAME", "unknown"),
    }


# ---------------------------------------------------------------------------
# AdaptiveRateLimiter
# ---------------------------------------------------------------------------

class AdaptiveRateLimiter:
    """Thread-safe adaptive rate limiter driven by API response headers.

    Args:
        enabled: Kill switch.  When ``False``, all methods are no-ops.
    """

    def __init__(self, *, enabled: bool = True) -> None:
        self._enabled = enabled
        self._cond = threading.Condition(threading.Lock())

        # Discovered from response headers
        self._remaining_tokens: int | None = None
        self._remaining_requests: int | None = None
        self._limit_tokens: int | None = None
        self._limit_requests: int | None = None
        self._reset_at: float = 0.0  # monotonic time when window resets

        # 429 backoff
        self._retry_after_until: float = 0.0  # monotonic time

        self._tags = _base_tags()

    # -- Public API ---------------------------------------------------------

    def acquire(self, estimated_tokens: int = 1) -> None:
        """Block until it is safe to send a request consuming *estimated_tokens*.

        When disabled or when no headers have been received yet (first call),
        returns immediately.
        """
        if not self._enabled:
            return

        t_start = time.monotonic()

        with self._cond:
            while True:
                now = time.monotonic()

                # 1. Honour 429 retry-after
                if self._retry_after_until > now:
                    wait = self._retry_after_until - now
                    self._cond.wait(timeout=wait)
                    continue

                # 2. First call -- no headers yet, let it through to discover limits
                if self._remaining_tokens is None:
                    break

                # 3. Check pacing: can we fit this request in the remaining budget?
                seconds_until_reset = max(self._reset_at - now, 0.1)
                if self._remaining_tokens >= estimated_tokens:
                    # Deduct optimistically (will be corrected by record_response)
                    self._remaining_tokens -= estimated_tokens
                    if self._remaining_requests is not None and self._remaining_requests > 0:
                        self._remaining_requests -= 1
                    break

                # 4. Not enough budget -- calculate how long to wait
                if self._limit_tokens and self._limit_tokens > 0:
                    # Tokens replenish linearly over the reset window
                    tokens_per_second = self._limit_tokens / max(seconds_until_reset, 1.0)
                    if tokens_per_second > 0:
                        wait = min(estimated_tokens / tokens_per_second, seconds_until_reset)
                    else:
                        wait = seconds_until_reset
                else:
                    wait = min(seconds_until_reset, 1.0)

                # Clamp wait to avoid excessively long sleeps
                wait = min(wait, 10.0)
                self._cond.wait(timeout=wait)

        waited = time.monotonic() - t_start
        if waited > 0.01:
            sentry_sdk.metrics.distribution(
                "rate_limiter.acquire_wait",
                waited,
                unit="second",
                attributes=self._tags,
            )

    def record_response(self, headers, usage=None) -> None:
        """Update internal state from a successful API response.

        Args:
            headers: The raw response headers (httpx ``Headers`` or dict-like).
            usage: The ``response.usage`` object (has ``total_tokens`` etc.).
        """
        if not self._enabled:
            return

        parsed = extract_headers(headers)
        if not parsed:
            return

        with self._cond:
            if "remaining_tokens" in parsed:
                self._remaining_tokens = parsed["remaining_tokens"]
            if "remaining_requests" in parsed:
                self._remaining_requests = parsed["remaining_requests"]
            if "limit_tokens" in parsed:
                self._limit_tokens = parsed["limit_tokens"]
            if "limit_requests" in parsed:
                self._limit_requests = parsed["limit_requests"]

            # Update reset time
            reset_duration = parsed.get("reset_tokens_duration", 0.0)
            if reset_duration > 0:
                self._reset_at = time.monotonic() + reset_duration

            self._cond.notify_all()

        # Metrics
        if usage and hasattr(usage, "total_tokens"):
            sentry_sdk.metrics.count(
                "rate_limiter.tokens_consumed",
                usage.total_tokens,
                attributes=self._tags,
            )
        if "remaining_tokens" in parsed:
            sentry_sdk.metrics.gauge(
                "rate_limiter.remaining_tokens",
                parsed["remaining_tokens"],
                attributes=self._tags,
            )
        if "limit_tokens" in parsed and parsed["limit_tokens"] > 0:
            utilization = 1.0 - (parsed.get("remaining_tokens", 0) / parsed["limit_tokens"])
            sentry_sdk.metrics.gauge(
                "rate_limiter.utilization",
                utilization,
                attributes=self._tags,
            )

    def record_429(self, retry_after_s: float = 1.0) -> None:
        """Record a 429 rate-limit hit; all threads will block until the retry-after window passes."""
        if not self._enabled:
            return

        with self._cond:
            new_until = time.monotonic() + retry_after_s
            # Only extend, never shorten
            if new_until > self._retry_after_until:
                self._retry_after_until = new_until
            self._cond.notify_all()

        sentry_sdk.metrics.count(
            "rate_limiter.throttled",
            1,
            attributes=self._tags,
        )
        logger.warning("Rate limited (429), backing off %.1fs", retry_after_s)
