import asyncio
import logging
import os
import pathlib
import shutil
import subprocess
import tempfile
import tomllib

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile, Form
from fastapi.responses import Response
from pydantic import BaseModel, Field, field_validator

from routes.auth import verify_token, verify_task_admin

logger = logging.getLogger("ws-orchestrator.routes.tasks")
router = APIRouter(
    prefix="/tasks",
    tags=["tasks"],
)

WS_DATA_MOUNT = os.environ.get("WS_DATA_MOUNT", "/mnt/ws-data")
MAX_FILE_SIZE = 50 * 1024 * 1024  # 50 MB

# Directory names at WS_DATA_MOUNT root that are reserved for system use
RESERVED_TASK_IDS = {"config"}


# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------


class TaskInfo(BaseModel):
    task_id: str
    description: str
    keywords: list[str] = []
    index: bool = True
    writable: list[str] = ["memories", "skills"]
    hidden: list[str] = ["task.toml"]
    guide: str = ""


class CreateTaskRequest(BaseModel):
    task_id: str = Field(..., pattern=r"^[a-z0-9][a-z0-9_-]{1,62}[a-z0-9]$")
    description: str = Field(default="", max_length=500)
    guide: str = ""
    keywords: list[str] = []
    index: bool = True
    writable: list[str] = ["memories", "skills"]
    hidden: list[str] = ["task.toml"]

    @field_validator("task_id")
    @classmethod
    def task_id_not_reserved(cls, v: str) -> str:
        if v in RESERVED_TASK_IDS:
            raise ValueError(f"'{v}' is a reserved name and cannot be used as a task ID")
        return v


class CreateTaskResponse(BaseModel):
    task_id: str
    description: str
    created: bool


class DeletePreview(BaseModel):
    task_id: str
    has_repo: bool
    document_count: int
    has_search_index: bool


class DocumentInfo(BaseModel):
    path: str
    size_bytes: int


class DocumentUploadResponse(BaseModel):
    task_id: str
    path: str
    size_bytes: int
    overwritten: bool


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _read_task_config(task_dir: pathlib.Path) -> dict:
    """Read task.toml from a task directory or bare repo."""
    defaults = {
        "description": "",
        "keywords": [],
        "index": True,
        "writable": ["memories", "skills"],
        "hidden": ["task.toml"],
        "guide": "",
    }

    # Try reading from bare repo via git show
    bare_repo = task_dir / "repo.git"
    if bare_repo.exists():
        try:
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
                return {
                    "description": config.get("description", ""),
                    "keywords": config.get("keywords", []),
                    "index": config.get("index", True),
                    "writable": config.get("permissions", {}).get(
                        "writable", ["memories", "skills"]
                    ),
                    "hidden": config.get("permissions", {}).get(
                        "hidden", ["task.toml"]
                    ),
                    "guide": config.get("guide", ""),
                }
        except Exception:
            pass

    # Try direct file (task.toml sitting alongside repo.git)
    task_toml_path = task_dir / "task.toml"
    if task_toml_path.exists():
        try:
            with open(task_toml_path, "rb") as f:
                config = tomllib.load(f)
            return {
                "description": config.get("description", ""),
                "keywords": config.get("keywords", []),
                "index": config.get("index", True),
                "writable": config.get("permissions", {}).get(
                    "writable", ["memories", "skills"]
                ),
                "hidden": config.get("permissions", {}).get(
                    "hidden", ["task.toml"]
                ),
                "guide": config.get("guide", ""),
            }
        except Exception:
            pass

    return defaults


def _to_toml_array(items: list[str]) -> str:
    return "[" + ", ".join(f'"{item}"' for item in items) + "]"


def _sanitize_doc_path(task_id: str, user_path: str) -> pathlib.Path:
    """Sanitize and resolve a document path, preventing traversal attacks."""
    docs_dir = pathlib.Path(WS_DATA_MOUNT) / task_id / "docs"
    resolved = (docs_dir / user_path).resolve()
    if not str(resolved).startswith(str(docs_dir.resolve())):
        raise HTTPException(status_code=400, detail="Invalid path: directory traversal")
    return resolved


# ---------------------------------------------------------------------------
# Task CRUD
# ---------------------------------------------------------------------------


@router.get("", response_model=list[TaskInfo], dependencies=[Depends(verify_token)])
async def list_tasks(search: str | None = None):
    """List all available tasks by reading task.toml from each repo directory."""
    repos_dir = pathlib.Path(WS_DATA_MOUNT)
    if not repos_dir.exists():
        return []

    tasks = []
    for task_dir in sorted(repos_dir.iterdir()):
        if not task_dir.is_dir() or task_dir.name.startswith("."):
            continue
        if task_dir.name in RESERVED_TASK_IDS:
            continue

        task_id = task_dir.name
        config = await asyncio.to_thread(_read_task_config, task_dir)

        if search:
            needle = search.lower()
            haystack = (
                task_id.lower()
                + " "
                + config["description"].lower()
                + " "
                + " ".join(k.lower() for k in config["keywords"])
            )
            if needle not in haystack:
                continue

        tasks.append(
            TaskInfo(
                task_id=task_id,
                description=config["description"],
                keywords=config["keywords"],
                index=config["index"],
                writable=config["writable"],
                hidden=config["hidden"],
                guide=config["guide"],
            )
        )

    return tasks


@router.get("/{task_id}", response_model=TaskInfo, dependencies=[Depends(verify_token)])
async def get_task(task_id: str):
    """Get details of a specific task."""
    repos_dir = pathlib.Path(WS_DATA_MOUNT)
    task_dir = repos_dir / task_id

    if not task_dir.exists():
        raise HTTPException(
            status_code=404, detail=f"Task {task_id} not found"
        )

    config = await asyncio.to_thread(_read_task_config, task_dir)
    return TaskInfo(
        task_id=task_id,
        description=config["description"],
        keywords=config["keywords"],
        index=config["index"],
        writable=config["writable"],
        hidden=config["hidden"],
        guide=config["guide"],
    )


@router.post(
    "",
    status_code=201,
    response_model=CreateTaskResponse,
    dependencies=[Depends(verify_task_admin)],
)
async def create_task(body: CreateTaskRequest):
    """Create a new task with bare repo, skeleton directories, and task.toml."""
    repos_dir = pathlib.Path(WS_DATA_MOUNT)
    task_dir = repos_dir / body.task_id

    # Idempotent: if repo already exists, return created=false
    if (task_dir / "repo.git").exists():
        config = _read_task_config(task_dir)
        return CreateTaskResponse(
            task_id=body.task_id,
            description=config["description"],
            created=False,
        )

    def _init_task():
        task_dir.mkdir(parents=True, exist_ok=True)
        docs_dir = task_dir / "docs"
        docs_dir.mkdir(exist_ok=True)

        with tempfile.TemporaryDirectory(prefix="ws-init-") as tmpdir:
            work_dir = os.path.join(tmpdir, "work")
            subprocess.run(
                ["git", "init", "--initial-branch=main", work_dir],
                check=True, capture_output=True, text=True,
            )
            subprocess.run(
                ["git", "-C", work_dir, "config", "user.email", "ws-init@workspace"],
                check=True, capture_output=True,
            )
            subprocess.run(
                ["git", "-C", work_dir, "config", "user.name", "Workspace Init"],
                check=True, capture_output=True,
            )

            # Create skeleton directories
            for d in ("skills", "memories"):
                dir_path = os.path.join(work_dir, d)
                os.makedirs(dir_path, exist_ok=True)
                gitkeep = os.path.join(dir_path, ".gitkeep")
                with open(gitkeep, "w") as f:
                    f.write("")

            # Write task.toml — escape values for valid TOML
            escaped_desc = body.description.replace('\\', '\\\\').replace('"', '\\"')
            toml_content = f'description = "{escaped_desc}"\n'
            if body.guide:
                escaped_guide = body.guide.replace('\\', '\\\\').replace('"""', '\\"\\"\\"\n')
                toml_content += f'guide = """\n{escaped_guide}\n"""\n'
            toml_content += f"keywords = {_to_toml_array(body.keywords)}\n"
            toml_content += f"index = {'true' if body.index else 'false'}\n\n"
            toml_content += "[permissions]\n"
            toml_content += f"writable = {_to_toml_array(body.writable)}\n"
            toml_content += f"hidden = {_to_toml_array(body.hidden)}\n"

            with open(os.path.join(work_dir, "task.toml"), "w") as f:
                f.write(toml_content)

            # Write .gitignore
            with open(os.path.join(work_dir, ".gitignore"), "w") as f:
                f.write(".search.db\nreference\n.ws\n")

            # Commit
            subprocess.run(
                ["git", "-C", work_dir, "add", "-A"],
                check=True, capture_output=True,
            )
            subprocess.run(
                ["git", "-C", work_dir, "commit", "-m", "Initialize task"],
                check=True, capture_output=True, text=True,
            )

            # Clone to bare repo
            bare_path = str(task_dir / "repo.git")
            subprocess.run(
                ["git", "clone", "--bare", work_dir, bare_path],
                check=True, capture_output=True, text=True,
            )

    await asyncio.to_thread(_init_task)

    logger.info("Task %s created", body.task_id)
    return CreateTaskResponse(
        task_id=body.task_id,
        description=body.description,
        created=True,
    )


@router.delete(
    "/{task_id}",
    dependencies=[Depends(verify_task_admin)],
)
async def delete_task(
    task_id: str, request: Request, force: bool = False
):
    """Delete a task. Without force=true, returns a preview. With force, deletes everything."""
    repos_dir = pathlib.Path(WS_DATA_MOUNT)
    task_dir = repos_dir / task_id

    if not task_dir.exists():
        raise HTTPException(status_code=404, detail=f"Task {task_id} not found")

    has_repo = (task_dir / "repo.git").exists()
    docs_dir = task_dir / "docs"
    doc_count = sum(1 for _ in docs_dir.rglob("*") if _.is_file()) if docs_dir.exists() else 0
    has_search_index = (task_dir / "search.db").exists() or (
        task_dir / "repo.git" / "search.db"
    ).exists()

    if not force:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Use ?force=true to confirm deletion",
                "preview": DeletePreview(
                    task_id=task_id,
                    has_repo=has_repo,
                    document_count=doc_count,
                    has_search_index=has_search_index,
                ).model_dump(),
            },
        )

    # Block if active sessions exist
    manager = request.app.state.manager
    active_sessions = [
        s for s in manager.list_sessions() if s.task_id == task_id
    ]
    if active_sessions:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot delete task with {len(active_sessions)} active session(s). Close them first.",
        )

    # Delete the task directory
    await asyncio.to_thread(shutil.rmtree, str(task_dir))

    # Revoke all scoped tokens for this task
    token_store = request.app.state.token_store
    token_store.revoke_tokens_for_task(task_id)

    logger.info("Task %s deleted (force)", task_id)
    return Response(status_code=204)


@router.post(
    "/{task_id}/index",
    status_code=202,
    dependencies=[Depends(verify_token)],
)
async def index_task(task_id: str, request: Request):
    """Launch an on-demand indexing job for a task."""
    repos_dir = pathlib.Path(WS_DATA_MOUNT)
    task_dir = repos_dir / task_id

    if not task_dir.exists():
        raise HTTPException(
            status_code=404, detail=f"Task {task_id} not found"
        )

    await request.app.state.launcher.start_index_job(task_id)
    return {"task_id": task_id, "message": "Indexing job launched"}


# ---------------------------------------------------------------------------
# Document management
# ---------------------------------------------------------------------------


@router.get(
    "/{task_id}/documents",
    response_model=list[DocumentInfo],
    dependencies=[Depends(verify_token)],
)
async def list_documents(task_id: str):
    """List all files in task docs directory."""
    repos_dir = pathlib.Path(WS_DATA_MOUNT)
    task_dir = repos_dir / task_id

    if not task_dir.exists():
        raise HTTPException(status_code=404, detail=f"Task {task_id} not found")

    docs_dir = task_dir / "docs"
    if not docs_dir.exists():
        return []

    documents = []
    for file_path in sorted(docs_dir.rglob("*")):
        if not file_path.is_file():
            continue
        rel_path = file_path.relative_to(docs_dir)
        documents.append(
            DocumentInfo(
                path=str(rel_path),
                size_bytes=file_path.stat().st_size,
            )
        )
    return documents


@router.post(
    "/{task_id}/documents",
    response_model=DocumentUploadResponse,
    status_code=201,
    dependencies=[Depends(verify_task_admin)],
)
async def upload_document(
    task_id: str,
    file: UploadFile,
    path: str = Form(default=""),
):
    """Upload a document to the task's docs directory."""
    repos_dir = pathlib.Path(WS_DATA_MOUNT)
    task_dir = repos_dir / task_id

    if not task_dir.exists():
        raise HTTPException(status_code=404, detail=f"Task {task_id} not found")

    # Determine final filename
    filename = path if path else file.filename
    if not filename:
        raise HTTPException(status_code=400, detail="No filename provided")

    dest = _sanitize_doc_path(task_id, filename)

    # Read and check size
    content = await file.read()
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(
            status_code=413,
            detail=f"File too large ({len(content)} bytes, max {MAX_FILE_SIZE})",
        )

    overwritten = dest.exists()

    dest.parent.mkdir(parents=True, exist_ok=True)
    await asyncio.to_thread(dest.write_bytes, content)

    logger.info(
        "Document uploaded: task=%s path=%s size=%d overwritten=%s",
        task_id,
        filename,
        len(content),
        overwritten,
    )

    return DocumentUploadResponse(
        task_id=task_id,
        path=filename,
        size_bytes=len(content),
        overwritten=overwritten,
    )


@router.delete(
    "/{task_id}/documents/{doc_path:path}",
    status_code=204,
    dependencies=[Depends(verify_task_admin)],
)
async def delete_document(task_id: str, doc_path: str):
    """Delete a document from the task's docs directory."""
    repos_dir = pathlib.Path(WS_DATA_MOUNT)
    task_dir = repos_dir / task_id

    if not task_dir.exists():
        raise HTTPException(status_code=404, detail=f"Task {task_id} not found")

    dest = _sanitize_doc_path(task_id, doc_path)

    if not dest.exists():
        raise HTTPException(status_code=404, detail=f"Document '{doc_path}' not found")

    await asyncio.to_thread(dest.unlink)

    # Clean up empty parent directories
    docs_dir = (pathlib.Path(WS_DATA_MOUNT) / task_id / "docs").resolve()
    parent = dest.parent
    while parent != docs_dir and parent.exists():
        try:
            parent.rmdir()  # Only works if empty
            parent = parent.parent
        except OSError:
            break

    logger.info("Document deleted: task=%s path=%s", task_id, doc_path)
