"""Unified observability for pipeline workers.

Provides two things:

1. ``tracked_processing(step, row_key)`` — context manager for wrapping
   the body of ``process_message``.  Creates a Sentry transaction, measures
   duration, and exposes ``tracker.record()`` for custom metrics.

2. ``WorkerMetrics`` — instantiated once in ``main()`` to handle
   success/error counters and resource-metric collection.

Together these give every pipeline worker the same level of observability
that extraction_worker has, with ~6 new lines per worker.

Usage — process_message::

    def process_message(row_key: str, step_id: str) -> None:
        with tracked_processing(step_id, row_key) as tracker:
            # ... do work, use sentry_sdk.start_span() for sub-steps ...
            tracker.record("chunks", 42)
            tracker.record("blob_size", 1024, unit="byte")

Usage — main::

    def main() -> None:
        metrics = WorkerMetrics("chunking-worker", "chunking")
        metrics.start_resource_collector()
        # ... in the result-handling block:
        #   metrics.on_success()
        #   metrics.on_transient_error()
        #   metrics.on_permanent_error()
"""

from __future__ import annotations

import logging
import os
import time
from contextlib import contextmanager
from typing import Generator

import sentry_sdk

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Shared tag builder
# ---------------------------------------------------------------------------

def _base_tags(step: str) -> dict[str, str]:
    """Tags applied to every metric emitted by the pipeline."""
    return {
        "step": step,
        "container.name": os.environ.get("CONTAINER_APP_NAME", "unknown"),
        "container.replica": os.environ.get("CONTAINER_APP_REPLICA_NAME", "unknown"),
        "container.revision": os.environ.get("CONTAINER_APP_REVISION", "unknown"),
    }


# ---------------------------------------------------------------------------
# ProcessingTracker — yielded by tracked_processing
# ---------------------------------------------------------------------------

class ProcessingTracker:
    """Accumulates custom metrics during a single ``process_message`` call.

    Yielded by ``tracked_processing``.  Workers call ``record()`` to emit
    distribution metrics and ``count()`` to emit counters, both namespaced
    under the step name.
    """

    __slots__ = ("_step", "_tags", "_t_start")

    def __init__(self, step: str, tags: dict[str, str]) -> None:
        self._step = step
        self._tags = tags
        self._t_start = time.monotonic()

    def record(
        self,
        name: str,
        value: float,
        *,
        unit: str = "none",
        tags: dict[str, str] | None = None,
    ) -> None:
        """Emit a distribution metric: ``{step}.{name}``.

        Example: ``tracker.record("blob_size", 1024, unit="byte")``
        emits ``extraction.blob_size``.
        """
        merged = {**self._tags, **(tags or {})}
        sentry_sdk.metrics.distribution(
            f"{self._step}.{name}", value, unit=unit, attributes=merged,
        )

    def count(
        self,
        name: str,
        value: int = 1,
        *,
        tags: dict[str, str] | None = None,
    ) -> None:
        """Emit a counter metric: ``{step}.{name}``."""
        merged = {**self._tags, **(tags or {})}
        sentry_sdk.metrics.count(
            f"{self._step}.{name}", value, attributes=merged,
        )

    @property
    def elapsed(self) -> float:
        """Seconds elapsed since this tracker was created."""
        return time.monotonic() - self._t_start


# ---------------------------------------------------------------------------
# tracked_processing — context manager for process_message
# ---------------------------------------------------------------------------

@contextmanager
def tracked_processing(
    step: str,
    row_key: str,
    *,
    extra_tags: dict[str, str] | None = None,
) -> Generator[ProcessingTracker, None, None]:
    """Wrap a ``process_message`` body with Sentry transaction + duration.

    On successful exit emits ``{step}.duration`` as a distribution metric.
    On exception the error propagates unchanged for the caller to handle.

    Args:
        step:       Pipeline step identifier (e.g. ``"chunking"``).
        row_key:    Document row key being processed.
        extra_tags: Optional extra tags for the transaction and metrics.
    """
    tags = _base_tags(step)
    if extra_tags:
        tags.update(extra_tags)

    tracker = ProcessingTracker(step, tags)

    # Set Sentry context so any exception captured during processing
    # automatically includes the document being worked on.
    sentry_sdk.set_context("pipeline", {
        "step": step,
        "row_key": row_key,
    })

    with sentry_sdk.start_transaction(op="pipeline.process", name=step) as txn:
        txn.set_tag("row_key", row_key)
        txn.set_tag("step_id", step)

        yield tracker

        # Only record duration on success (errors skew percentiles)
        sentry_sdk.metrics.distribution(
            f"{step}.duration", tracker.elapsed, unit="second", attributes=tags,
        )


# ---------------------------------------------------------------------------
# WorkerMetrics — instantiated once per worker in main()
# ---------------------------------------------------------------------------

class WorkerMetrics:
    """Success/error counters and resource-metrics bootstrapper.

    Instantiate once in ``main()`` and call ``on_success()``,
    ``on_transient_error()``, or ``on_permanent_error()`` after each
    message is resolved.

    Args:
        service_name: Human-readable service name (e.g. ``"chunking-worker"``).
        step:         Pipeline step identifier (e.g. ``"chunking"``).
    """

    __slots__ = ("_service_name", "_step", "_tags", "_stop_resources")

    def __init__(self, service_name: str, step: str) -> None:
        self._service_name = service_name
        self._step = step
        self._tags = _base_tags(step)
        self._stop_resources: callable | None = None

    # -- Resource metrics ---------------------------------------------------

    def start_resource_collector(
        self,
        interval: int | None = None,
        disk_paths: list[str] | None = None,
    ) -> None:
        """Start the background resource-metrics daemon thread.

        Delegates to ``resource_metrics.start_resource_metrics()``.
        No-op when SENTRY_DSN is unset.
        """
        if self._stop_resources is not None:
            self._stop_resources()

        from resource_metrics import start_resource_metrics

        self._stop_resources = start_resource_metrics(
            self._service_name,
            extra_tags={"step": self._step},
            interval=interval,
            disk_paths=disk_paths,
        )

    def stop_resource_collector(self) -> None:
        """Stop the background resource-metrics thread."""
        if self._stop_resources is not None:
            self._stop_resources()
            self._stop_resources = None

    # -- Per-message counters -----------------------------------------------

    def on_success(self) -> None:
        """Record a successfully processed document."""
        sentry_sdk.metrics.count(
            f"{self._step}.documents_processed", 1, attributes=self._tags,
        )

    def on_transient_error(self) -> None:
        """Record a transient error (message will retry via queue visibility)."""
        sentry_sdk.metrics.count(
            f"{self._step}.errors", 1,
            attributes={**self._tags, "error_type": "transient"},
        )

    def on_permanent_error(self) -> None:
        """Record a permanent error (message removed, error written to SQL)."""
        sentry_sdk.metrics.count(
            f"{self._step}.errors", 1,
            attributes={**self._tags, "error_type": "permanent"},
        )
