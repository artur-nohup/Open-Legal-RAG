"""Workspace worker -- runs as a Container App Job.

Supports two modes via the MODE environment variable:

MODE=session (default):
  Full lifecycle -- setup -> WebSocket loop -> incremental index on teardown -> push

MODE=index:
  Index-only -- setup workspace (no branch) -> run search index -> copy index back -> exit
  No WebSocket, no session branch, no git commit/push.
"""

import asyncio
import logging
import os
import shutil
import signal
import subprocess
import time
import tomllib

import sentry_sdk
from sentry_config import init_sentry
from resource_metrics import start_resource_metrics
from setup import setup_workspace

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logging.getLogger("azure").setLevel(logging.WARNING)
logger = logging.getLogger("ws-worker")

init_sentry("ws-worker")

MODE = os.environ.get("MODE", "session")
TASK_ID = os.environ["TASK_ID"]
SESSION_ID = os.environ.get("SESSION_ID") or (
    f"index-{TASK_ID}" if MODE == "index" else None
)
if SESSION_ID is None:
    SESSION_ID = os.environ["SESSION_ID"]  # raise if missing in session mode

# ORCHESTRATOR_URL is required for session mode, optional for index mode
ORCHESTRATOR_URL = os.environ.get("ORCHESTRATOR_URL", "")
if MODE == "session" and not ORCHESTRATOR_URL:
    ORCHESTRATOR_URL = os.environ["ORCHESTRATOR_URL"]  # raise if missing

SEARCH_BINARY = "/usr/local/bin/search"
WS_DATA_MOUNT = os.environ.get("WS_DATA_MOUNT", "/mnt/ws-data")


def _find_search_db(workspace_dir: str) -> str:
    """Return the path to .search.db, checking .ws/ first (hidden file support)."""
    hidden_path = os.path.join(workspace_dir, ".ws", ".search.db")
    if os.path.exists(hidden_path):
        return hidden_path
    return os.path.join(workspace_dir, ".search.db")


def run_search_validation(workspace_dir: str):
    """Run search validate to check skills/ and memories/ frontmatter."""
    if not os.path.exists(SEARCH_BINARY):
        logger.info("Search binary not found, skipping validation")
        return
    with sentry_sdk.start_span(op="search.validate", name="search validate") as span:
        t0 = time.monotonic()
        try:
            result = subprocess.run(
                [SEARCH_BINARY, "validate"],
                cwd=workspace_dir,
                capture_output=True,
                text=True,
                timeout=30,
            )
            dur = int((time.monotonic() - t0) * 1000)
            span.set_data("exit_code", result.returncode)
            ok = result.returncode == 0
            sentry_sdk.metrics.count("ws.search.validate", 1, attributes={"success": str(ok)})
            sentry_sdk.metrics.distribution("ws.search.validate.duration", dur, unit="millisecond")
            if ok:
                summary = result.stdout.strip().split('\n')[-1] if result.stdout.strip() else "no output"
                logger.info("Validation passed: %s", summary)
            else:
                span.set_status("internal_error")
                logger.warning("Validation found errors:\n%s", result.stdout[:500])
        except subprocess.TimeoutExpired:
            span.set_status("deadline_exceeded")
            sentry_sdk.metrics.count("ws.search.validate", 1, attributes={"success": "False"})
            logger.warning("Validation timed out")
        except Exception as e:
            span.set_status("internal_error")
            sentry_sdk.metrics.count("ws.search.validate", 1, attributes={"success": "False"})
            logger.warning("Validation error: %s", e)


def run_search_index(workspace_dir: str):
    """Run incremental search index (hash-based dedup skips unchanged chunks)."""
    if not os.path.exists(SEARCH_BINARY):
        logger.info("Search binary not found, skipping index")
        return
    with sentry_sdk.start_span(op="search.index", name="search index") as span:
        t0 = time.monotonic()
        try:
            result = subprocess.run(
                [SEARCH_BINARY, "index"],
                cwd=workspace_dir,
                capture_output=True,
                text=True,
                timeout=120,
                env={
                    **os.environ,
                    "SEARCH_DB": _find_search_db(workspace_dir),
                    "WORKSPACE_DIR": workspace_dir,
                },
            )
            dur = int((time.monotonic() - t0) * 1000)
            span.set_data("exit_code", result.returncode)
            ok = result.returncode == 0
            sentry_sdk.metrics.count("ws.search.index", 1, attributes={"success": str(ok)})
            sentry_sdk.metrics.distribution("ws.search.index.duration", dur, unit="millisecond")
            if ok:
                logger.info("Search index updated")
                if result.stdout:
                    span.set_data("output", result.stdout[:500])
            else:
                span.set_status("internal_error")
                logger.warning("Search index failed: %s", result.stderr[:200])
        except subprocess.TimeoutExpired:
            span.set_status("deadline_exceeded")
            sentry_sdk.metrics.count("ws.search.index", 1, attributes={"success": "False"})
            logger.warning("Search index timed out")
        except Exception as e:
            span.set_status("internal_error")
            sentry_sdk.metrics.count("ws.search.index", 1, attributes={"success": "False"})
            logger.warning("Search index error: %s", e)


def copy_index_back(workspace_dir: str, task_id: str):
    """Copy the search index from workspace back to Azure Files."""
    index_src = _find_search_db(workspace_dir)
    if os.path.exists(index_src):
        index_dst_dir = os.path.join(WS_DATA_MOUNT, task_id)
        os.makedirs(index_dst_dir, exist_ok=True)
        index_dst = os.path.join(index_dst_dir, "search.db")
        logger.info("Copying search index back to %s", index_dst)
        shutil.copy2(index_src, index_dst)
    else:
        logger.info("No search index to copy back")


def should_index(workspace_dir: str) -> bool:
    """Check if task.toml has index = true.

    Checks the original location first, then falls back to ``.ws/task.toml``
    (where ``_hide_files()`` moves it during session setup).
    """
    for path in [
        os.path.join(workspace_dir, "task.toml"),
        os.path.join(workspace_dir, ".ws", "task.toml"),
    ]:
        if os.path.exists(path):
            try:
                with open(path, "rb") as f:
                    config = tomllib.load(f)
                return config.get("index", True)
            except Exception:
                continue
    return False


async def run_index_mode():
    """Index-only mode: setup, index, copy back, exit."""
    logger.info("Running in INDEX mode for task=%s", TASK_ID)
    sentry_sdk.metrics.count("ws.session.started", 1, attributes={"mode": "index"})

    stop_metrics = start_resource_metrics(
        "ws-worker",
        extra_tags={"mode": "index", "task_id": TASK_ID, "session_id": SESSION_ID},
        disk_paths=["/workspace"],
    )

    try:
        with sentry_sdk.start_transaction(op="session", name="ws-worker index") as txn:
            txn.set_tag("mode", "index")
            txn.set_tag("task_id", TASK_ID)
            txn.set_tag("session_id", SESSION_ID)

            with sentry_sdk.start_span(op="session.setup", name="setup workspace"):
                workspace_dir = setup_workspace(SESSION_ID, TASK_ID, mode="index")
            logger.info("Workspace ready at %s", workspace_dir)

            run_search_index(workspace_dir)
            copy_index_back(workspace_dir, TASK_ID)

        logger.info("Index mode complete for task=%s", TASK_ID)
    finally:
        stop_metrics()


async def run_session_mode():
    """Session mode: full lifecycle with WebSocket loop."""
    from teardown import teardown_workspace
    from ws_client import WorkerWebSocketClient

    shutdown_event = asyncio.Event()

    def handle_signal(sig, frame):
        logger.info("Received signal %d, initiating shutdown", sig)
        shutdown_event.set()

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    # Set session-scoped Sentry tags (available on all events for this session)
    sentry_sdk.set_tag("mode", "session")
    sentry_sdk.set_tag("task_id", TASK_ID)
    sentry_sdk.set_tag("session_id", SESSION_ID)
    sentry_sdk.metrics.count("ws.session.started", 1, attributes={"mode": "session"})

    stop_metrics = start_resource_metrics(
        "ws-worker",
        extra_tags={"mode": "session", "task_id": TASK_ID, "session_id": SESSION_ID},
        disk_paths=["/workspace", "/mnt/ws-data"],
    )

    # Phase 1: Setup (pre-built index copied from Azure Files -- search works immediately)
    logger.info("Setting up workspace for session=%s task=%s", SESSION_ID, TASK_ID)
    with sentry_sdk.start_transaction(op="session.setup", name="ws-worker setup") as txn:
        txn.set_tag("task_id", TASK_ID)
        txn.set_tag("session_id", SESSION_ID)
        workspace_dir = setup_workspace(SESSION_ID, TASK_ID, mode="session")
    logger.info("Workspace ready at %s", workspace_dir)

    # Phase 1.5: First-session indexing -- if index=true and no pre-built index exists,
    # run the indexer now and persist the result for future sessions.
    index_path = _find_search_db(workspace_dir)
    if should_index(workspace_dir) and not os.path.exists(index_path):
        logger.info("First session for task=%s: running initial search index", TASK_ID)
        with sentry_sdk.start_transaction(op="search.initial_index", name="ws-worker initial index"):
            run_search_index(workspace_dir)
            copy_index_back(workspace_dir, TASK_ID)

    # Phase 2: Connect and serve
    ws_url = f"wss://{ORCHESTRATOR_URL.replace('https://', '').rstrip('/')}/ws/worker/{SESSION_ID}"
    logger.info("Connecting to orchestrator at %s", ws_url)

    # Build a teardown callable that the WebSocket client invokes BEFORE
    # sending shutdown_complete.  This ensures the session branch is pushed
    # to the bare repo before the orchestrator attempts auto-merge.
    teardown_done = False

    def do_teardown():
        nonlocal teardown_done
        if teardown_done:
            return
        teardown_done = True
        logger.info("Starting teardown for session=%s", SESSION_ID)
        with sentry_sdk.start_transaction(op="session.teardown", name="ws-worker teardown") as txn:
            txn.set_tag("task_id", TASK_ID)
            txn.set_tag("session_id", SESSION_ID)
            run_search_validation(workspace_dir)
            run_search_index(workspace_dir)
            with sentry_sdk.start_span(op="teardown.git", name="git commit & push"):
                teardown_workspace(SESSION_ID, TASK_ID, workspace_dir)
        logger.info("Teardown complete")

    client = WorkerWebSocketClient(
        ws_url=ws_url,
        workspace_dir=workspace_dir,
        shutdown_event=shutdown_event,
        teardown_callback=do_teardown,
    )

    try:
        await client.run()
    except Exception as e:
        sentry_sdk.capture_exception(e)
        logger.exception("Worker error: %s", e)
    finally:
        # Fallback: run teardown if it wasn't triggered via the WebSocket
        # shutdown flow (e.g. unexpected disconnect, signal).
        do_teardown()
        stop_metrics()
        logger.info("Exiting")


async def main():
    try:
        if MODE == "index":
            await run_index_mode()
        else:
            await run_session_mode()
    finally:
        sentry_sdk.flush(timeout=2.0)


if __name__ == "__main__":
    asyncio.run(main())
