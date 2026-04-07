"""Auto-merge — merges completed session branches back to main.

After a session closes, its branch (session/{session_id}) is pushed to the
bare repo on Azure Files. This module:
1. Detects completed branches ready for merge
2. Attempts fast-forward or clean merge
3. On conflict: optionally starts a merge-agent session to resolve via LLM
"""

import logging
import os
import subprocess
import tempfile
from dataclasses import dataclass

logger = logging.getLogger("ws-orchestrator.merge")

WS_DATA_MOUNT = os.environ.get("WS_DATA_MOUNT", "/mnt/ws-data")


@dataclass
class MergeResult:
    branch: str
    success: bool
    strategy: str  # "fast_forward", "clean_merge", "conflict", "error"
    message: str


def list_session_branches(task_id: str) -> list[str]:
    """List all session branches in a task's bare repo."""
    bare_repo = os.path.join(WS_DATA_MOUNT, task_id, "repo.git")
    if not os.path.exists(bare_repo):
        return []

    try:
        result = subprocess.run(
            ["git", "--git-dir", bare_repo, "branch", "--list", "session/*"],
            capture_output=True, text=True, timeout=10,
        )
        if result.returncode != 0:
            return []
        return [b.strip().lstrip("* ") for b in result.stdout.strip().split("\n") if b.strip()]
    except Exception as e:
        logger.warning("Cannot list branches for task %s: %s", task_id, e)
        return []


def merge_branch(task_id: str, branch: str) -> MergeResult:
    """Attempt to merge a session branch into main.

    Uses a temporary working copy (clone from bare repo) to perform the merge,
    then pushes the result back.
    """
    bare_repo = os.path.join(WS_DATA_MOUNT, task_id, "repo.git")

    with tempfile.TemporaryDirectory(prefix="ws-merge-") as tmpdir:
        work_dir = os.path.join(tmpdir, "work")

        try:
            # Clone the bare repo
            subprocess.run(
                ["git", "clone", bare_repo, work_dir],
                check=True, capture_output=True, text=True, timeout=30,
            )

            # Configure git
            subprocess.run(["git", "-C", work_dir, "config", "user.email", "ws-merge@workspace"],
                          check=True, capture_output=True)
            subprocess.run(["git", "-C", work_dir, "config", "user.name", "Workspace Merge"],
                          check=True, capture_output=True)

            # Fetch the branch
            subprocess.run(
                ["git", "-C", work_dir, "fetch", "origin", branch],
                check=True, capture_output=True, text=True, timeout=30,
            )

            # Check if main exists
            main_check = subprocess.run(
                ["git", "-C", work_dir, "rev-parse", "--verify", "main"],
                capture_output=True, text=True,
            )
            if main_check.returncode != 0:
                # No main branch yet — just rename the session branch to main
                subprocess.run(
                    ["git", "-C", work_dir, "checkout", "-b", "main", f"origin/{branch}"],
                    check=True, capture_output=True, text=True,
                )
                subprocess.run(
                    ["git", "-C", work_dir, "push", "origin", "main"],
                    check=True, capture_output=True, text=True, timeout=30,
                )
                _delete_remote_branch(work_dir, branch)
                return MergeResult(branch=branch, success=True,
                                   strategy="fast_forward", message="Created main from session branch")

            # Checkout main
            subprocess.run(
                ["git", "-C", work_dir, "checkout", "main"],
                check=True, capture_output=True, text=True,
            )

            # Try fast-forward first
            ff_result = subprocess.run(
                ["git", "-C", work_dir, "merge", "--ff-only", f"origin/{branch}"],
                capture_output=True, text=True,
            )
            if ff_result.returncode == 0:
                subprocess.run(
                    ["git", "-C", work_dir, "push", "origin", "main"],
                    check=True, capture_output=True, text=True, timeout=30,
                )
                _delete_remote_branch(work_dir, branch)
                return MergeResult(branch=branch, success=True,
                                   strategy="fast_forward", message="Fast-forward merge")

            # Try regular merge
            merge_result = subprocess.run(
                ["git", "-C", work_dir, "merge", f"origin/{branch}",
                 "-m", f"Merge {branch} into main"],
                capture_output=True, text=True,
            )
            if merge_result.returncode == 0:
                subprocess.run(
                    ["git", "-C", work_dir, "push", "origin", "main"],
                    check=True, capture_output=True, text=True, timeout=30,
                )
                _delete_remote_branch(work_dir, branch)
                return MergeResult(branch=branch, success=True,
                                   strategy="clean_merge", message="Clean merge (no conflicts)")

            # Merge conflict detected
            # Abort the merge to clean up
            subprocess.run(
                ["git", "-C", work_dir, "merge", "--abort"],
                capture_output=True, text=True,
            )

            # Get the conflicting files for the report
            diff_result = subprocess.run(
                ["git", "-C", work_dir, "diff", "--name-only", "main", f"origin/{branch}"],
                capture_output=True, text=True,
            )
            conflicting_files = diff_result.stdout.strip()

            return MergeResult(
                branch=branch, success=False,
                strategy="conflict",
                message=f"Merge conflict detected. Changed files:\n{conflicting_files}",
            )

        except subprocess.CalledProcessError as e:
            return MergeResult(
                branch=branch, success=False,
                strategy="error",
                message=f"Git error: {e.stderr or e.stdout or str(e)}",
            )
        except Exception as e:
            return MergeResult(
                branch=branch, success=False,
                strategy="error", message=str(e),
            )


def merge_all_branches(task_id: str) -> list[MergeResult]:
    """Attempt to merge all session branches for a task."""
    branches = list_session_branches(task_id)
    if not branches:
        return []

    results = []
    for branch in branches:
        logger.info("Merging %s for task %s", branch, task_id)
        result = merge_branch(task_id, branch)
        results.append(result)
        logger.info("Merge %s: %s (%s)", branch, result.strategy, result.message[:100])
    return results


def get_conflict_diff(task_id: str, branch: str) -> str | None:
    """Get the diff between main and a conflicting branch for LLM resolution."""
    bare_repo = os.path.join(WS_DATA_MOUNT, task_id, "repo.git")

    try:
        result = subprocess.run(
            ["git", "--git-dir", bare_repo, "diff", "main", branch],
            capture_output=True, text=True, timeout=30,
        )
        if result.returncode == 0:
            return result.stdout
    except Exception:
        pass
    return None


def _delete_remote_branch(work_dir: str, branch: str):
    """Delete a branch from the remote (bare repo)."""
    try:
        subprocess.run(
            ["git", "-C", work_dir, "push", "origin", "--delete", branch],
            capture_output=True, text=True, timeout=10,
        )
    except Exception as e:
        logger.warning("Could not delete branch %s: %s", branch, e)
