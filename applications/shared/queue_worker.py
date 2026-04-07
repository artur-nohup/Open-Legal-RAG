"""Shared rolling queue-consumer loop with in-flight caps and lease renewal."""

from __future__ import annotations

import concurrent.futures
import logging
import time
from dataclasses import dataclass
from typing import Any, Callable


@dataclass
class QueueTask:
    """Tracks one in-flight queue message."""

    message: Any
    row_key: str
    step_id: str
    next_renewal_at: float


def run_worker_loop(
    *,
    is_running: Callable[[], bool],
    queue: Any,
    submit_task: Callable[[Any], tuple[concurrent.futures.Future, str, str]],
    on_success: Callable[[QueueTask], None],
    on_transient_error: Callable[[QueueTask, Exception], None],
    on_permanent_error: Callable[[QueueTask, Exception], None],
    transient_exceptions: tuple[type[Exception], ...],
    max_in_flight: int,
    visibility_timeout: int,
    poll_interval: float,
    receive_batch_limit: int,
    visibility_renew_interval: float,
    logger: logging.Logger,
) -> None:
    """Run a rolling queue worker loop.

    Properties:
    - Fixed `max_in_flight` cap.
    - Rolling scheduling (refill slots immediately when tasks finish).
    - Periodic visibility renewal for long-running jobs.
    """
    in_flight: dict[concurrent.futures.Future, QueueTask] = {}
    can_renew = hasattr(queue, "renew_message_visibility")

    while is_running():
        # Refill free slots immediately (rolling scheduler).
        while is_running() and len(in_flight) < max_in_flight:
            open_slots = max_in_flight - len(in_flight)
            to_receive = min(open_slots, receive_batch_limit)
            messages = queue.receive_messages(
                max_messages=to_receive,
                visibility_timeout=visibility_timeout,
            )
            if not messages:
                break

            now = time.monotonic()
            for message in messages:
                future, row_key, step_id = submit_task(message)
                in_flight[future] = QueueTask(
                    message=message,
                    row_key=row_key,
                    step_id=step_id,
                    next_renewal_at=now + visibility_renew_interval,
                )

        if not in_flight:
            time.sleep(poll_interval)
            continue

        done, _ = concurrent.futures.wait(
            list(in_flight.keys()),
            timeout=poll_interval,
            return_when=concurrent.futures.FIRST_COMPLETED,
        )

        for future in done:
            task = in_flight.pop(future)
            try:
                future.result()
                on_success(task)
            except transient_exceptions as exc:
                on_transient_error(task, exc)
            except Exception as exc:
                on_permanent_error(task, exc)

        if not can_renew:
            continue

        now = time.monotonic()
        for task in in_flight.values():
            if now < task.next_renewal_at:
                continue
            try:
                task.message = queue.renew_message_visibility(
                    task.message,
                    visibility_timeout=visibility_timeout,
                )
                task.next_renewal_at = now + visibility_renew_interval
            except Exception:
                task.next_renewal_at = now + max(5.0, visibility_renew_interval / 2.0)
                logger.warning(
                    "Failed to renew visibility for row_key=%s step_id=%s",
                    task.row_key,
                    task.step_id,
                    exc_info=True,
                )
