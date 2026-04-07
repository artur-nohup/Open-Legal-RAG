"""Merge endpoints — trigger and monitor branch merges."""

import logging
from fastapi import APIRouter, Depends
from pydantic import BaseModel

from routes.auth import verify_token
from merge import merge_all_branches, merge_branch, list_session_branches

logger = logging.getLogger("ws-orchestrator.routes.merge")
router = APIRouter(
    prefix="/merge",
    tags=["merge"],
    dependencies=[Depends(verify_token)],
)


class MergeResultResponse(BaseModel):
    branch: str
    success: bool
    strategy: str
    message: str


class MergeSummary(BaseModel):
    task_id: str
    total: int
    succeeded: int
    conflicts: int
    errors: int
    results: list[MergeResultResponse]


@router.get("/{task_id}/branches")
async def get_branches(task_id: str):
    """List all session branches for a task."""
    branches = list_session_branches(task_id)
    return {"task_id": task_id, "branches": branches}


@router.post("/{task_id}", response_model=MergeSummary)
async def merge_task_branches(task_id: str):
    """Merge all session branches for a task into main."""
    results = merge_all_branches(task_id)

    succeeded = sum(1 for r in results if r.success)
    conflicts = sum(1 for r in results if r.strategy == "conflict")
    errors = sum(1 for r in results if r.strategy == "error")

    return MergeSummary(
        task_id=task_id,
        total=len(results),
        succeeded=succeeded,
        conflicts=conflicts,
        errors=errors,
        results=[MergeResultResponse(
            branch=r.branch, success=r.success,
            strategy=r.strategy, message=r.message,
        ) for r in results],
    )


@router.post("/{task_id}/{branch:path}", response_model=MergeResultResponse)
async def merge_single_branch(task_id: str, branch: str):
    """Merge a specific branch into main."""
    result = merge_branch(task_id, branch)
    return MergeResultResponse(
        branch=result.branch, success=result.success,
        strategy=result.strategy, message=result.message,
    )
