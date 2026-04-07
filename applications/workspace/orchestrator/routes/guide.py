import logging
import os
import pathlib
import subprocess

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from routes.auth import verify_token

logger = logging.getLogger("ws-orchestrator.routes.guide")
router = APIRouter(
    tags=["guide"],
    dependencies=[Depends(verify_token)],
)

WS_DATA_MOUNT = os.environ.get("WS_DATA_MOUNT", "/mnt/ws-data")

# Load embedded default guide at module load time
_DEFAULT_GUIDE = (
    pathlib.Path(__file__).resolve().parent.parent / "default_guide.txt"
).read_text()


class GuideResponse(BaseModel):
    system_guide: str
    task_guide: str = ""


def _read_system_guide() -> str:
    """Read .guide.txt from WS_DATA_MOUNT/config/, falling back to root then embedded default."""
    for candidate in (
        pathlib.Path(WS_DATA_MOUNT) / "config" / ".guide.txt",
        pathlib.Path(WS_DATA_MOUNT) / ".guide.txt",  # backwards compat
    ):
        if candidate.exists():
            try:
                return candidate.read_text()
            except Exception:
                pass
    return _DEFAULT_GUIDE


def _read_task_guide(task_id: str) -> str:
    """Read guide field from task.toml in a task's bare repo."""
    bare_repo = pathlib.Path(WS_DATA_MOUNT) / task_id / "repo.git"
    if not bare_repo.exists():
        return ""

    try:
        import tomllib

        result = subprocess.run(
            [
                "git",
                "--git-dir",
                str(bare_repo),
                "show",
                "HEAD:task.toml",
            ],
            capture_output=True,
            timeout=5,
        )
        if result.returncode == 0:
            config = tomllib.loads(result.stdout.decode("utf-8"))
            return config.get("guide", "")
    except Exception:
        pass

    return ""


@router.get("/guide", response_model=GuideResponse)
async def get_guide():
    """Return the system guide."""
    import asyncio
    system_guide = await asyncio.to_thread(_read_system_guide)
    return GuideResponse(system_guide=system_guide)


@router.get("/tasks/{task_id}/guide", response_model=GuideResponse)
async def get_task_guide(task_id: str):
    """Return system guide combined with task-specific guide."""
    import asyncio
    task_dir = pathlib.Path(WS_DATA_MOUNT) / task_id
    if not task_dir.exists():
        raise HTTPException(
            status_code=404, detail=f"Task {task_id} not found"
        )

    system_guide, task_guide = await asyncio.gather(
        asyncio.to_thread(_read_system_guide),
        asyncio.to_thread(_read_task_guide, task_id),
    )
    return GuideResponse(
        system_guide=system_guide,
        task_guide=task_guide,
    )
