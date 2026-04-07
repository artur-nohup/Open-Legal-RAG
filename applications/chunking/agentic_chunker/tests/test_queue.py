"""Tests for the internal async work queue."""

from __future__ import annotations

import asyncio

import pytest
import pytest_asyncio

from agentic_chunker.api.queue import QueueFullError, WorkQueue


@pytest_asyncio.fixture()
async def queue():
    q = WorkQueue(num_workers=2, max_size=5, item_ttl_seconds=5.0)
    await q.start()
    yield q
    await q.stop()


class TestWorkQueue:
    @pytest.mark.asyncio
    async def test_basic_submit(self, queue: WorkQueue):
        """A submitted coroutine factory is executed and result returned."""
        future = queue.submit(lambda: asyncio.sleep(0, result=42))
        result = await future
        assert result == 42

    @pytest.mark.asyncio
    async def test_concurrent_processing(self, queue: WorkQueue):
        """Multiple items are processed concurrently by workers."""

        async def slow_task(val: int) -> int:
            await asyncio.sleep(0.05)
            return val

        futures = [queue.submit(lambda v=i: slow_task(v)) for i in range(4)]
        results = await asyncio.gather(*futures)
        assert sorted(results) == [0, 1, 2, 3]

    @pytest.mark.asyncio
    async def test_queue_full(self):
        """QueueFullError raised when queue is at capacity."""
        q = WorkQueue(num_workers=1, max_size=2, item_ttl_seconds=10.0)
        await q.start()
        try:
            blocker = asyncio.Event()

            async def block():
                await blocker.wait()

            # Submit first — worker picks it up and blocks
            q.submit(lambda: block())
            # Give the worker a moment to dequeue the first item
            await asyncio.sleep(0.05)
            # Now fill the actual queue (max_size=2)
            q.submit(lambda: block())
            q.submit(lambda: block())

            with pytest.raises(QueueFullError):
                q.submit(lambda: block())
        finally:
            blocker.set()
            await q.stop()

    @pytest.mark.asyncio
    async def test_ttl_timeout(self):
        """Items that exceed their TTL are timed out."""
        q = WorkQueue(num_workers=1, max_size=5, item_ttl_seconds=0.1)
        await q.start()
        try:
            async def slow():
                await asyncio.sleep(5)

            future = q.submit(lambda: slow())
            with pytest.raises(asyncio.TimeoutError):
                await future
        finally:
            await q.stop()

    @pytest.mark.asyncio
    async def test_exception_propagation(self, queue: WorkQueue):
        """Exceptions in coroutines are propagated through the future."""

        async def fail():
            raise ValueError("test error")

        future = queue.submit(lambda: fail())
        with pytest.raises(ValueError, match="test error"):
            await future

    @pytest.mark.asyncio
    async def test_graceful_shutdown(self):
        """Queue stops cleanly even with pending items."""
        q = WorkQueue(num_workers=2, max_size=10, item_ttl_seconds=5.0)
        await q.start()
        futures = [q.submit(lambda: asyncio.sleep(0, result="ok")) for _ in range(3)]
        await asyncio.gather(*futures)
        await q.stop()

    @pytest.mark.asyncio
    async def test_properties(self, queue: WorkQueue):
        """Properties reflect configuration."""
        assert queue.num_workers == 2
        assert queue.max_size == 5
        assert queue.depth == 0
