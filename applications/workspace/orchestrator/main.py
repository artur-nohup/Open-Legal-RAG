import logging
import os
import shutil
from contextlib import asynccontextmanager

import sentry_sdk
from fastapi import FastAPI
from sentry_config import init_sentry
from resource_metrics import start_resource_metrics

from session_manager import SessionManager
from job_launcher import JobLauncher
from routes import sessions, tasks, tokens, merge as merge_routes, guide, skills_memories
from routes.tokens import TokenStore
from ws_handler import router as ws_router

WS_DATA_MOUNT = os.environ.get("WS_DATA_MOUNT", "/mnt/ws-data")
CONFIG_DIR = os.path.join(WS_DATA_MOUNT, "config")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logging.getLogger("azure").setLevel(logging.WARNING)
logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
logger = logging.getLogger("ws-orchestrator")

init_sentry("ws-orchestrator")


def _migrate_config_files():
    """One-time migration: move root-level config files into config/ subfolder."""
    os.makedirs(CONFIG_DIR, exist_ok=True)

    for filename in (".tokens.json", ".guide.txt"):
        new_path = os.path.join(CONFIG_DIR, filename)
        old_path = os.path.join(WS_DATA_MOUNT, filename)
        if not os.path.exists(new_path) and os.path.exists(old_path):
            shutil.move(old_path, new_path)
            logger.info("Migrated %s -> config/%s", filename, filename)


@asynccontextmanager
async def lifespan(app: FastAPI):
    _migrate_config_files()

    manager = SessionManager()
    launcher = JobLauncher()
    token_store = TokenStore(os.path.join(CONFIG_DIR, ".tokens.json"))

    app.state.manager = manager
    app.state.launcher = launcher
    app.state.token_store = token_store

    stop_metrics = start_resource_metrics(
        "ws-orchestrator",
        disk_paths=[WS_DATA_MOUNT],
    )

    logger.info("Workspace orchestrator started (token store: %s)", token_store._path)

    yield

    await manager.shutdown()
    stop_metrics()
    sentry_sdk.flush(timeout=2.0)
    logger.info("Workspace orchestrator stopped")


app = FastAPI(title="Workspace Orchestrator", lifespan=lifespan)
app.include_router(sessions.router)
app.include_router(tasks.router)
app.include_router(tokens.router)
app.include_router(merge_routes.router)
app.include_router(guide.router)
app.include_router(skills_memories.router)
app.include_router(ws_router)


@app.get("/health")
async def health():
    return {"status": "healthy"}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)
