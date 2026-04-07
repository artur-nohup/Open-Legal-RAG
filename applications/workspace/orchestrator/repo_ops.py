"""Git operations on bare repos for CRUD without requiring a session."""

import asyncio
import logging
import os
import subprocess
import tempfile

logger = logging.getLogger("ws-orchestrator.repo_ops")

# Per-task locks to prevent concurrent writes
_task_locks: dict[str, asyncio.Lock] = {}


def _get_lock(task_id: str) -> asyncio.Lock:
    return _task_locks.setdefault(task_id, asyncio.Lock())


def _run_git(args: list[str], **kwargs) -> subprocess.CompletedProcess:
    kwargs.setdefault("capture_output", True)
    kwargs.setdefault("text", True)
    kwargs.setdefault("timeout", 30)
    return subprocess.run(["git"] + args, **kwargs)


def _detect_branch(bare_repo: str) -> str:
    """Detect the default branch of a bare repo (main or master)."""
    result = _run_git(["--git-dir", bare_repo, "symbolic-ref", "HEAD"])
    if result.returncode == 0:
        ref = result.stdout.strip()  # e.g. refs/heads/main
        return ref.rsplit("/", 1)[-1]
    return "main"  # fallback


async def list_files(ws_data: str, task_id: str, directory: str) -> list[dict]:
    """List files in a directory via git ls-tree. Returns [{path, type}]."""
    bare_repo = os.path.join(ws_data, task_id, "repo.git")

    def _list():
        result = _run_git(
            ["--git-dir", bare_repo, "ls-tree", "--name-only", f"HEAD:{directory}"]
        )
        if result.returncode != 0:
            return []
        items = []
        for name in result.stdout.strip().split("\n"):
            if not name:
                continue
            # Check if it's a tree (directory) or blob (file)
            check = _run_git(
                ["--git-dir", bare_repo, "ls-tree", f"HEAD:{directory}/{name}"]
            )
            item_type = "tree" if check.returncode == 0 and check.stdout.strip() else "blob"
            items.append({"path": f"{directory}/{name}", "type": item_type})
        return items

    return await asyncio.to_thread(_list)


async def read_file(ws_data: str, task_id: str, path: str) -> str | None:
    """Read file content via git show HEAD:<path>."""
    bare_repo = os.path.join(ws_data, task_id, "repo.git")

    def _read():
        result = _run_git(["--git-dir", bare_repo, "show", f"HEAD:{path}"])
        if result.returncode != 0:
            return None
        return result.stdout

    return await asyncio.to_thread(_read)


async def write_file(
    ws_data: str, task_id: str, path: str, content: str, message: str
) -> None:
    """Write file: clone-to-tmp, write, commit, push."""
    bare_repo = os.path.join(ws_data, task_id, "repo.git")
    lock = _get_lock(task_id)

    async with lock:

        def _write():
            branch = _detect_branch(bare_repo)
            with tempfile.TemporaryDirectory(prefix="ws-repo-") as tmpdir:
                work_dir = os.path.join(tmpdir, "work")
                _run_git(["clone", bare_repo, work_dir], check=True)
                _run_git(
                    ["-C", work_dir, "config", "user.email", "ws-api@workspace"],
                    check=True,
                )
                _run_git(
                    ["-C", work_dir, "config", "user.name", "Workspace API"],
                    check=True,
                )

                file_path = os.path.join(work_dir, path)
                os.makedirs(os.path.dirname(file_path), exist_ok=True)
                with open(file_path, "w", encoding="utf-8") as f:
                    f.write(content)

                _run_git(["-C", work_dir, "add", path], check=True)
                _run_git(
                    ["-C", work_dir, "commit", "-m", message],
                    check=True,
                )
                _run_git(["-C", work_dir, "push", "origin", branch], check=True)

        await asyncio.to_thread(_write)


async def delete_file(
    ws_data: str, task_id: str, path: str, message: str
) -> bool:
    """Delete file: clone-to-tmp, delete, commit, push. Returns True if file existed."""
    bare_repo = os.path.join(ws_data, task_id, "repo.git")
    lock = _get_lock(task_id)

    async with lock:

        def _delete():
            branch = _detect_branch(bare_repo)
            with tempfile.TemporaryDirectory(prefix="ws-repo-") as tmpdir:
                work_dir = os.path.join(tmpdir, "work")
                _run_git(["clone", bare_repo, work_dir], check=True)
                _run_git(
                    ["-C", work_dir, "config", "user.email", "ws-api@workspace"],
                    check=True,
                )
                _run_git(
                    ["-C", work_dir, "config", "user.name", "Workspace API"],
                    check=True,
                )

                file_path = os.path.join(work_dir, path)
                if not os.path.exists(file_path):
                    return False

                os.remove(file_path)
                _run_git(["-C", work_dir, "add", path], check=True)
                _run_git(
                    ["-C", work_dir, "commit", "-m", message],
                    check=True,
                )
                _run_git(["-C", work_dir, "push", "origin", branch], check=True)
                return True

        return await asyncio.to_thread(_delete)
