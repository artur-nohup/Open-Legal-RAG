"""Background resource-utilisation metrics emitted via Sentry SDK.

Runs a daemon thread that periodically samples process memory, CPU, disk
usage, and thread count, then emits them as Sentry gauges.  Works inside
Linux containers (reads /proc and cgroup) without requiring psutil.

Usage:
    from resource_metrics import start_resource_metrics

    stop = start_resource_metrics("ws-worker", extra_tags={"session_id": "abc"})
    # ... later, on shutdown:
    stop()
"""

import logging
import os
import shutil
import threading
import time

import sentry_sdk

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Sampling helpers (stdlib only — no psutil)
# ---------------------------------------------------------------------------

def _read_rss_bytes() -> int:
    """Current RSS from /proc/self/status (Linux) or getrusage fallback."""
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) * 1024  # KB -> bytes
    except Exception:
        pass
    import resource as _res
    import sys
    rss = _res.getrusage(_res.RUSAGE_SELF).ru_maxrss
    if sys.platform == "darwin":
        return rss  # already bytes on macOS
    return rss * 1024


def _read_memory_limit_bytes() -> int | None:
    """Container memory limit from cgroup v2 or v1.  Returns None if unlimited."""
    for path in (
        "/sys/fs/cgroup/memory.max",                    # cgroup v2
        "/sys/fs/cgroup/memory/memory.limit_in_bytes",  # cgroup v1
    ):
        try:
            with open(path) as f:
                val = f.read().strip()
            if val in ("max", "9223372036854771712"):
                return None  # unlimited
            return int(val)
        except Exception:
            continue
    return None


def _cpu_percent(prev_cpu: float, prev_wall: float) -> tuple[float, float, float]:
    """Return (cpu_pct, new_cpu_time, new_wall_time)."""
    now_cpu = time.process_time()
    now_wall = time.monotonic()
    wall_delta = now_wall - prev_wall
    if wall_delta <= 0:
        return 0.0, now_cpu, now_wall
    pct = ((now_cpu - prev_cpu) / wall_delta) * 100.0
    return pct, now_cpu, now_wall


def _thread_count() -> int:
    """Number of active threads in this process."""
    return threading.active_count()


def _open_fds() -> int | None:
    """Number of open file descriptors (Linux only)."""
    try:
        return len(os.listdir("/proc/self/fd"))
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Background collector
# ---------------------------------------------------------------------------

_DEFAULT_INTERVAL = int(os.environ.get("RESOURCE_METRICS_INTERVAL", "30"))


def start_resource_metrics(
    service_name: str,
    extra_tags: dict[str, str] | None = None,
    interval: int | None = None,
    disk_paths: list[str] | None = None,
) -> callable:
    """Start a daemon thread that emits resource gauges.

    Args:
        service_name: Value for the ``service`` tag.
        extra_tags: Additional tags (e.g. session_id, task_id).
        interval: Seconds between samples.  Defaults to the
            ``RESOURCE_METRICS_INTERVAL`` env var (30 if unset).
        disk_paths: Filesystem paths to report disk usage for.

    Returns:
        A callable that stops the collector thread.
    """
    if interval is None:
        interval = _DEFAULT_INTERVAL
    if not os.environ.get("SENTRY_DSN"):
        logger.debug("SENTRY_DSN not set, skipping resource metrics")
        return lambda: None

    tags = {
        "service": service_name,
        "container.name": os.environ.get("CONTAINER_APP_NAME", "unknown"),
        "container.replica": os.environ.get("CONTAINER_APP_REPLICA_NAME", "unknown"),
    }
    if extra_tags:
        tags.update(extra_tags)

    stop_event = threading.Event()

    def _loop():
        prev_cpu = time.process_time()
        prev_wall = time.monotonic()
        mem_limit = _read_memory_limit_bytes()

        while not stop_event.wait(timeout=interval):
            try:
                # Memory
                rss = _read_rss_bytes()
                sentry_sdk.metrics.gauge(
                    "process.memory.rss", rss, unit="byte", attributes=tags,
                )
                if mem_limit:
                    pct = (rss / mem_limit) * 100.0
                    sentry_sdk.metrics.gauge(
                        "process.memory.percent", pct, unit="percent", attributes=tags,
                    )

                # CPU
                cpu_pct, prev_cpu, prev_wall = _cpu_percent(prev_cpu, prev_wall)
                sentry_sdk.metrics.gauge(
                    "process.cpu.percent", cpu_pct, unit="percent", attributes=tags,
                )

                # Threads
                sentry_sdk.metrics.gauge(
                    "process.threads", _thread_count(), attributes=tags,
                )

                # Open file descriptors (Linux)
                fds = _open_fds()
                if fds is not None:
                    sentry_sdk.metrics.gauge(
                        "process.open_fds", fds, attributes=tags,
                    )

                # Disk
                for path in (disk_paths or []):
                    if os.path.exists(path):
                        usage = shutil.disk_usage(path)
                        disk_tags = {**tags, "mount": path}
                        sentry_sdk.metrics.gauge(
                            "disk.used", usage.used, unit="byte", attributes=disk_tags,
                        )
                        sentry_sdk.metrics.gauge(
                            "disk.percent",
                            (usage.used / usage.total) * 100.0 if usage.total else 0,
                            unit="percent",
                            attributes=disk_tags,
                        )

            except Exception:
                logger.debug("Resource metrics sample failed", exc_info=True)

    thread = threading.Thread(target=_loop, name=f"{service_name}-metrics", daemon=True)
    thread.start()
    logger.info("Resource metrics collector started (interval=%ds)", interval)

    def stop():
        stop_event.set()
        thread.join(timeout=5)

    return stop
