"""CRUD endpoints for skills and memories stored in task bare repos."""

import logging
import os
import pathlib

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from frontmatter import Frontmatter, parse_frontmatter, render_frontmatter, validate_item
from repo_ops import list_files, read_file, write_file, delete_file
from routes.auth import verify_token, verify_task_admin

logger = logging.getLogger("ws-orchestrator.routes.skills_memories")
router = APIRouter(tags=["skills_memories"])

WS_DATA_MOUNT = os.environ.get("WS_DATA_MOUNT", "/mnt/ws-data")


# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------


class SkillMemoryItem(BaseModel):
    name: str
    description: str
    tags: list[str]
    type: str  # "skill" or "memory"


class SkillMemoryDetail(SkillMemoryItem):
    content: str  # full markdown body


class CreateUpdateRequest(BaseModel):
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*[a-z0-9]$")
    description: str = Field(min_length=1)
    tags: list[str] = []
    content: str = ""


class ValidationResult(BaseModel):
    results: list[dict]  # [{path, status, errors, warnings}]
    total: int
    ok: int
    errors: int


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _plural(item_type: str) -> str:
    """Return the plural directory name for an item type."""
    if item_type == "memory":
        return "memories"
    return f"{item_type}s"


def _check_task_exists(task_id: str):
    task_dir = pathlib.Path(WS_DATA_MOUNT) / task_id
    if not task_dir.exists():
        raise HTTPException(status_code=404, detail=f"Task {task_id} not found")


async def _list_items(task_id: str, item_type: str) -> list[SkillMemoryItem]:
    """List all items of a type (skills or memories) with parsed frontmatter."""
    directory = _plural(item_type)
    files = await list_files(WS_DATA_MOUNT, task_id, directory)
    items = []
    for f in files:
        path = f["path"]
        if not path.endswith(".md"):
            continue
        content = await read_file(WS_DATA_MOUNT, task_id, path)
        if content is None:
            continue
        fm, _, found = parse_frontmatter(content)
        name = os.path.splitext(os.path.basename(path))[0]
        items.append(
            SkillMemoryItem(
                name=fm.name if found and fm.name else name,
                description=fm.description if found else "",
                tags=fm.tags if found else [],
                type=item_type,
            )
        )
    return items


async def _get_item(task_id: str, item_type: str, name: str) -> SkillMemoryDetail:
    """Get a single item with full content."""
    path = f"{_plural(item_type)}/{name}.md"
    content = await read_file(WS_DATA_MOUNT, task_id, path)
    if content is None:
        raise HTTPException(
            status_code=404,
            detail=f"{item_type.capitalize()} '{name}' not found",
        )
    fm, body, found = parse_frontmatter(content)
    return SkillMemoryDetail(
        name=fm.name if found and fm.name else name,
        description=fm.description if found else "",
        tags=fm.tags if found else [],
        type=item_type,
        content=body,
    )


async def _create_or_update(
    task_id: str,
    item_type: str,
    body: CreateUpdateRequest,
    *,
    must_exist: bool = False,
    must_not_exist: bool = False,
) -> SkillMemoryDetail:
    """Create or update a skill/memory file."""
    path = f"{_plural(item_type)}/{body.name}.md"

    existing = await read_file(WS_DATA_MOUNT, task_id, path)
    if must_not_exist and existing is not None:
        raise HTTPException(
            status_code=409,
            detail=f"{item_type.capitalize()} '{body.name}' already exists",
        )
    if must_exist and existing is None:
        raise HTTPException(
            status_code=404,
            detail=f"{item_type.capitalize()} '{body.name}' not found",
        )

    fm = Frontmatter(name=body.name, description=body.description, tags=body.tags)
    content = render_frontmatter(fm, body.content)

    errors = validate_item(path, content, item_type)
    if errors:
        raise HTTPException(status_code=422, detail={"validation_errors": errors})

    action = "Update" if existing is not None else "Create"
    await write_file(
        WS_DATA_MOUNT,
        task_id,
        path,
        content,
        f"{action} {item_type} {body.name}",
    )

    return SkillMemoryDetail(
        name=body.name,
        description=body.description,
        tags=body.tags,
        type=item_type,
        content=body.content,
    )


# ---------------------------------------------------------------------------
# Skills endpoints
# ---------------------------------------------------------------------------


@router.get(
    "/tasks/{task_id}/skills",
    response_model=list[SkillMemoryItem],
    dependencies=[Depends(verify_token)],
)
async def list_skills(task_id: str):
    _check_task_exists(task_id)
    return await _list_items(task_id, "skill")


@router.get(
    "/tasks/{task_id}/skills/{name}",
    response_model=SkillMemoryDetail,
    dependencies=[Depends(verify_token)],
)
async def get_skill(task_id: str, name: str):
    _check_task_exists(task_id)
    return await _get_item(task_id, "skill", name)


@router.post(
    "/tasks/{task_id}/skills",
    response_model=SkillMemoryDetail,
    status_code=201,
    dependencies=[Depends(verify_task_admin)],
)
async def create_skill(task_id: str, body: CreateUpdateRequest):
    _check_task_exists(task_id)
    return await _create_or_update(task_id, "skill", body, must_not_exist=True)


@router.put(
    "/tasks/{task_id}/skills/{name}",
    response_model=SkillMemoryDetail,
    dependencies=[Depends(verify_task_admin)],
)
async def update_skill(task_id: str, name: str, body: CreateUpdateRequest):
    _check_task_exists(task_id)
    if body.name != name:
        raise HTTPException(status_code=400, detail="Name in body must match URL")
    return await _create_or_update(task_id, "skill", body, must_exist=True)


@router.delete(
    "/tasks/{task_id}/skills/{name}",
    status_code=204,
    dependencies=[Depends(verify_task_admin)],
)
async def delete_skill(task_id: str, name: str):
    _check_task_exists(task_id)
    path = f"skills/{name}.md"
    deleted = await delete_file(
        WS_DATA_MOUNT, task_id, path, f"Delete skill {name}"
    )
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Skill '{name}' not found")


# ---------------------------------------------------------------------------
# Memories endpoints
# ---------------------------------------------------------------------------


@router.get(
    "/tasks/{task_id}/memories",
    response_model=list[SkillMemoryItem],
    dependencies=[Depends(verify_token)],
)
async def list_memories(task_id: str):
    _check_task_exists(task_id)
    return await _list_items(task_id, "memory")


@router.get(
    "/tasks/{task_id}/memories/{name}",
    response_model=SkillMemoryDetail,
    dependencies=[Depends(verify_token)],
)
async def get_memory(task_id: str, name: str):
    _check_task_exists(task_id)
    return await _get_item(task_id, "memory", name)


@router.post(
    "/tasks/{task_id}/memories",
    response_model=SkillMemoryDetail,
    status_code=201,
    dependencies=[Depends(verify_token)],
)
async def create_memory(task_id: str, body: CreateUpdateRequest):
    _check_task_exists(task_id)
    return await _create_or_update(task_id, "memory", body, must_not_exist=True)


@router.put(
    "/tasks/{task_id}/memories/{name}",
    response_model=SkillMemoryDetail,
    dependencies=[Depends(verify_token)],
)
async def update_memory(task_id: str, name: str, body: CreateUpdateRequest):
    _check_task_exists(task_id)
    if body.name != name:
        raise HTTPException(status_code=400, detail="Name in body must match URL")
    return await _create_or_update(task_id, "memory", body, must_exist=True)


@router.delete(
    "/tasks/{task_id}/memories/{name}",
    status_code=204,
    dependencies=[Depends(verify_token)],
)
async def delete_memory(task_id: str, name: str):
    _check_task_exists(task_id)
    path = f"memories/{name}.md"
    deleted = await delete_file(
        WS_DATA_MOUNT, task_id, path, f"Delete memory {name}"
    )
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Memory '{name}' not found")


# ---------------------------------------------------------------------------
# Validate endpoint
# ---------------------------------------------------------------------------


@router.post(
    "/tasks/{task_id}/validate",
    response_model=ValidationResult,
    dependencies=[Depends(verify_token)],
)
async def validate_task(task_id: str):
    """Validate all skills and memories in a task."""
    _check_task_exists(task_id)
    results = []
    ok_count = 0
    error_count = 0

    for item_type in ("skill", "memory"):
        directory = _plural(item_type)
        files = await list_files(WS_DATA_MOUNT, task_id, directory)
        for f in files:
            path = f["path"]
            if not path.endswith(".md"):
                continue
            content = await read_file(WS_DATA_MOUNT, task_id, path)
            if content is None:
                continue

            errors = validate_item(path, content, item_type)
            # Separate errors from warnings (memory body length is a warning)
            real_errors = [e for e in errors if "recommend" not in e]
            warnings = [e for e in errors if "recommend" in e]

            status = "ok" if not real_errors else "error"
            if status == "ok":
                ok_count += 1
            else:
                error_count += 1

            results.append(
                {
                    "path": path,
                    "status": status,
                    "errors": real_errors,
                    "warnings": warnings,
                }
            )

    return ValidationResult(
        results=results,
        total=len(results),
        ok=ok_count,
        errors=error_count,
    )
