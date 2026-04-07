"""Setup workspace: clone bare repo, create branch, copy reference docs."""

import logging
import os
import shutil
import subprocess
import tomllib
from pathlib import Path

logger = logging.getLogger("ws-worker.setup")

# Single mount point (Azure Files mounted by CA Job)
WS_DATA_MOUNT = os.environ.get("WS_DATA_MOUNT", "/mnt/ws-data")

WORKSPACE_BASE = "/workspace"


def _hide_files(workspace_dir: str):
    """Move files listed in ``permissions.hidden`` into ``.ws/``.

    Files inside ``.ws/`` are invisible to ``ls`` (it's a dotfile directory),
    keeping worker configuration out of the agent's view.  Internal tools
    (search binary, git, etc.) are unaffected.

    If ``[permissions].hidden`` is absent, the default is ``["task.toml"]``.
    """
    # task.toml is still at its original location (called after _enforce_permissions)
    task_toml = os.path.join(workspace_dir, "task.toml")
    hidden: list[str] = ["task.toml"]  # default

    if os.path.exists(task_toml):
        try:
            with open(task_toml, "rb") as f:
                config = tomllib.load(f)
            hidden = config.get("permissions", {}).get("hidden", hidden)
        except Exception:
            pass

    if not hidden:
        return

    ws_internal = os.path.join(workspace_dir, ".ws")
    os.makedirs(ws_internal, exist_ok=True)

    for item in hidden:
        src = os.path.join(workspace_dir, item)
        if os.path.exists(src):
            dst = os.path.join(ws_internal, item)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.move(src, dst)
            logger.info("Hidden: %s -> .ws/%s", item, item)

    # Clean up .ws/ if nothing was actually moved
    if not os.listdir(ws_internal):
        os.rmdir(ws_internal)


def _enforce_permissions(workspace_dir: str):
    """Set directory permissions based on task.toml [permissions] section.

    Directories listed in ``permissions.writable`` remain read-write.
    All other top-level directories (excluding dotfiles like ``.git``) are
    made read-only via ``chmod -R a-w``.  ``task.toml`` itself is also
    made read-only so the agent cannot modify task configuration.

    If ``[permissions]`` is absent or ``writable`` is not set, the default
    writable list is ``["memories", "skills"]``.
    """
    task_toml = os.path.join(workspace_dir, "task.toml")
    writable = ["memories", "skills"]  # defaults

    if os.path.exists(task_toml):
        try:
            with open(task_toml, "rb") as f:
                config = tomllib.load(f)
            writable = config.get("permissions", {}).get("writable", writable)
        except Exception:
            pass

    # Make non-writable top-level directories read-only
    for entry in os.listdir(workspace_dir):
        if entry.startswith("."):  # skip .git, .search.db, .gitignore
            continue
        entry_path = os.path.join(workspace_dir, entry)
        if os.path.isdir(entry_path) and entry not in writable:
            subprocess.run(
                ["chmod", "-R", "a-w", entry_path],
                capture_output=True,
            )
            logger.info("Set %s to read-only", entry)

    # Make task.toml itself read-only
    if os.path.exists(task_toml):
        os.chmod(task_toml, 0o444)
        logger.info("Set task.toml to read-only")


def setup_workspace(session_id: str, task_id: str, mode: str = "session") -> str:
    """Set up the workspace directory for a session.

    Args:
        session_id: The session identifier.
        task_id: The task identifier.
        mode: "session" (default) for full lifecycle with branch creation,
              "index" to skip branch creation (stay on main/HEAD).

    Returns the workspace directory path.
    """
    workspace_dir = WORKSPACE_BASE
    os.makedirs(workspace_dir, exist_ok=True)

    # 1. Clone bare git repo to workspace
    bare_repo = os.path.join(WS_DATA_MOUNT, task_id, "repo.git")
    if os.path.exists(bare_repo):
        logger.info("Cloning bare repo from %s", bare_repo)
        subprocess.run(
            ["git", "clone", bare_repo, workspace_dir],
            check=True,
            capture_output=True,
            text=True,
        )
    else:
        # No repo exists yet -- initialize a new one
        logger.info("No bare repo found for task %s, initializing new workspace", task_id)
        subprocess.run(["git", "init", workspace_dir], check=True, capture_output=True)
        os.makedirs(os.path.join(workspace_dir, "skills"), exist_ok=True)
        os.makedirs(os.path.join(workspace_dir, "memories"), exist_ok=True)
        # Create default task.toml
        task_toml = os.path.join(workspace_dir, "task.toml")
        if not os.path.exists(task_toml):
            with open(task_toml, "w") as f:
                f.write(
                    f'description = "{task_id}"\n'
                    f'keywords = []\n'
                    f'index = true\n'
                    f'\n'
                    f'[permissions]\n'
                    f'writable = ["memories", "skills"]\n'
                    f'hidden = ["task.toml"]\n'
                )

    # 2. Create session branch (only in session mode)
    if mode == "session":
        branch_name = f"session/{session_id}"
        logger.info("Creating branch %s", branch_name)
        subprocess.run(
            ["git", "-C", workspace_dir, "checkout", "-b", branch_name],
            check=True,
            capture_output=True,
            text=True,
        )
    else:
        logger.info("Index mode: staying on current branch (no session branch)")

    # Configure git user for commits
    subprocess.run(
        ["git", "-C", workspace_dir, "config", "user.email", "ws-worker@workspace"],
        check=True, capture_output=True,
    )
    subprocess.run(
        ["git", "-C", workspace_dir, "config", "user.name", "Workspace Worker"],
        check=True, capture_output=True,
    )

    # 3. Create .gitignore for workspace-specific files
    gitignore_path = os.path.join(workspace_dir, ".gitignore")
    if not os.path.exists(gitignore_path):
        with open(gitignore_path, "w") as f:
            f.write(".search.db\nreference\n.ws\n")

    # 4. Copy reference docs into workspace (local copy, no mount dependency)
    reference_dir = os.path.join(WS_DATA_MOUNT, task_id, "docs")
    copy_target = os.path.join(workspace_dir, "reference")
    if os.path.exists(reference_dir):
        logger.info("Copying reference docs from %s", reference_dir)
        shutil.copytree(reference_dir, copy_target)
    else:
        logger.info("No reference docs found for task %s", task_id)
        os.makedirs(copy_target, exist_ok=True)

    # 5. Copy SQLite search index to local disk (if exists)
    index_src = os.path.join(WS_DATA_MOUNT, task_id, "search.db")
    index_dst = os.path.join(workspace_dir, ".search.db")
    if os.path.exists(index_src):
        logger.info("Copying search index from %s", index_src)
        shutil.copy2(index_src, index_dst)

    # 6. Copy system guide and task guide into .ws/
    ws_internal = os.path.join(workspace_dir, ".ws")
    os.makedirs(ws_internal, exist_ok=True)

    # Look for system guide in config/ subfolder first, then root (backwards compat)
    guide_src = os.path.join(WS_DATA_MOUNT, "config", ".guide.txt")
    if not os.path.exists(guide_src):
        guide_src = os.path.join(WS_DATA_MOUNT, ".guide.txt")
    if os.path.exists(guide_src):
        shutil.copy2(guide_src, os.path.join(ws_internal, "guide.txt"))
        logger.info("Copied system guide to .ws/guide.txt (from %s)", guide_src)

    task_toml_path = os.path.join(workspace_dir, "task.toml")
    if os.path.exists(task_toml_path):
        try:
            with open(task_toml_path, "rb") as f:
                config = tomllib.load(f)
            task_guide = config.get("guide", "")
            if task_guide:
                with open(os.path.join(ws_internal, "task-guide.txt"), "w") as f:
                    f.write(task_guide)
                logger.info("Wrote task guide to .ws/task-guide.txt")
        except Exception as e:
            logger.warning("Could not read task guide from task.toml: %s", e)

    # Clean up .ws/ if nothing was placed in it
    if os.path.isdir(ws_internal) and not os.listdir(ws_internal):
        os.rmdir(ws_internal)

    # 7. Enforce directory permissions (session mode only -- indexer needs
    #    write access everywhere)
    if mode == "session":
        _enforce_permissions(workspace_dir)
        _hide_files(workspace_dir)

    logger.info("Workspace setup complete: %s", workspace_dir)
    return workspace_dir
