"""Internal async work queue with a fixed worker pool.

Provides backpressure (``QueueFullError`` when at capacity) and per-item
TTL so zombie requests don't waste LLM tokens.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


class QueueFullError(Exception):
    """Raised when the work queue cannot accept more items."""


@dataclass
class _WorkItem:
    """Internal wrapper around a queued piece of work."""

    coro_factory: Callable[[], Coroutine[Any, Any, Any]]
    future: asyncio.Future[Any]
    enqueued_at: float = field(default_factory=time.monotonic)


class WorkQueue:
    """Async queue backed by a fixed-size worker pool.

    Parameters
    ----------
    num_workers:
        Number of concurrent workers that drain the queue.
    max_size:
        Maximum number of items that can be queued.  ``submit()`` raises
        ``QueueFullError`` when this limit is reached.
    item_ttl_seconds:
        Maximum wall-clock time (including time spent waiting in the
        queue) before an item is considered timed-out.
    """

    def __init__(
        self,
        num_workers: int = 3,
        max_size: int = 20,
        item_ttl_seconds: float = 200.0,
    ) -> None:
        self._num_workers = num_workers
        self._max_size = max_size
        self._item_ttl = item_ttl_seconds
        self._queue: asyncio.Queue[_WorkItem | None] = asyncio.Queue(maxsize=max_size)
        self._workers: list[asyncio.Task[None]] = []

    # -- public properties ---------------------------------------------------

    @property
    def depth(self) -> int:
        """Number of items currently waiting in the queue."""
        return self._queue.qsize()

    @property
    def num_workers(self) -> int:
        return self._num_workers

    @property
    def max_size(self) -> int:
        return self._max_size

    # -- lifecycle -----------------------------------------------------------

    async def start(self) -> None:
        """Spawn the worker tasks."""
        for worker_id in range(self._num_workers):
            task = asyncio.create_task(self._worker(worker_id))
            self._workers.append(task)
        logger.info(
            "WorkQueue started: %d workers, max_size=%d, item_ttl=%.1fs",
            self._num_workers,
            self._max_size,
            self._item_ttl,
        )

    async def stop(self) -> None:
        """Gracefully shut down all workers."""
        for _ in self._workers:
            await self._queue.put(None)  # sentinel
        await asyncio.gather(*self._workers, return_exceptions=True)
        self._workers.clear()
        logger.info("WorkQueue stopped")

    # -- submitting work -----------------------------------------------------

    def submit(self, coro_factory: Callable[[], Coroutine[Any, Any, Any]]) -> asyncio.Future[Any]:
        """Enqueue a unit of work and return a Future for its result.

        Parameters
        ----------
        coro_factory:
            A zero-argument callable that returns a coroutine.  The
            coroutine is created only when a worker picks up the item.

        Raises
        ------
        QueueFullError
            If the queue is at capacity.
        """
        loop = asyncio.get_running_loop()
        future: asyncio.Future[Any] = loop.create_future()
        item = _WorkItem(coro_factory=coro_factory, future=future)
        try:
            self._queue.put_nowait(item)
        except asyncio.QueueFull:
            raise QueueFullError(
                f"Work queue is full ({self._max_size} items). Try again later."
            )
        return future

    # -- worker loop ---------------------------------------------------------

    async def _worker(self, worker_id: int) -> None:
        """Continuously dequeue and execute work items."""
        while True:
            item = await self._queue.get()
            if item is None:
                # Shutdown sentinel
                self._queue.task_done()
                break

            try:
                elapsed = time.monotonic() - item.enqueued_at
                remaining_ttl = self._item_ttl - elapsed

                if remaining_ttl <= 0:
                    item.future.set_exception(
                        asyncio.TimeoutError("Item expired while waiting in queue")
                    )
                    continue

                result = await asyncio.wait_for(
                    item.coro_factory(),
                    timeout=remaining_ttl,
                )
                item.future.set_result(result)

            except asyncio.TimeoutError:
                item.future.set_exception(
                    asyncio.TimeoutError("Processing timed out")
                )
            except BaseException as exc:
                item.future.set_exception(exc)
            finally:
                self._queue.task_done()
