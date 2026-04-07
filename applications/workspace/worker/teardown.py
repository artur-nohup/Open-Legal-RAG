"""Teardown workspace: commit, push, copy indexes back."""

import logging
import os
import shutil
import subprocess

logger = logging.getLogger("ws-worker.teardown")

WS_DATA_MOUNT = os.environ.get("WS_DATA_MOUNT", "/mnt/ws-data")


def teardown_workspace(session_id: str, task_id: str, workspace_dir: str):
    """Commit any changes, push the session branch, copy indexes back."""

    # 0. Restore write permissions so git can stage all files.
    #    During setup, non-writable directories were made read-only via chmod.
    subprocess.run(
        ["chmod", "-R", "u+w", workspace_dir],
        capture_output=True,
    )

    # 0.5. Restore hidden files from .ws/ before git operations.
    #      Files moved into .ws/ during setup must be back at their original
    #      locations so git sees no changes relative to the committed tree.
    ws_internal = os.path.join(workspace_dir, ".ws")
    if os.path.exists(ws_internal):
        for item in os.listdir(ws_internal):
            src = os.path.join(ws_internal, item)
            dst = os.path.join(workspace_dir, item)
            if not os.path.exists(dst):  # don't overwrite if agent created something
                shutil.move(src, dst)
                logger.info("Restored hidden file: .ws/%s -> %s", item, item)
        # Remove .ws/ directory
        shutil.rmtree(ws_internal, ignore_errors=True)

    # 0.7. Validation is handled by the caller (main.py run_search_validation)
    #      before teardown_workspace is invoked. No need to run it again here.

    # 1. Stage and commit any changes
    logger.info("Staging changes in %s", workspace_dir)

    # Add all tracked and new files (but .search.db and reference are in .gitignore)
    subprocess.run(
        ["git", "-C", workspace_dir, "add", "-A"],
        capture_output=True, text=True,
    )

    # Check if there are changes to commit
    status = subprocess.run(
        ["git", "-C", workspace_dir, "status", "--porcelain"],
        capture_output=True, text=True,
    )

    if status.stdout.strip():
        logger.info("Committing changes")
        subprocess.run(
            ["git", "-C", workspace_dir, "commit", "-m",
             f"Session {session_id}: workspace changes"],
            check=True, capture_output=True, text=True,
        )
    else:
        logger.info("No changes to commit")

    # 2. Push session branch back to bare repo
    bare_repo = os.path.join(WS_DATA_MOUNT, task_id, "repo.git")
    branch_name = f"session/{session_id}"

    if not os.path.exists(bare_repo):
        # First session for this task: create the bare repo so we have
        # somewhere to push to.  Without this, all work from the first
        # session would be silently lost.
        logger.info("Bare repo missing — creating %s", bare_repo)
        os.makedirs(bare_repo, exist_ok=True)
        subprocess.run(
            ["git", "init", "--bare", bare_repo],
            check=True, capture_output=True, text=True,
        )

    # Ensure the "origin" remote points at the bare repo.  setup.py
    # doesn't add a remote when it creates a brand-new workspace, so
    # we may need to add one here.
    remote_check = subprocess.run(
        ["git", "-C", workspace_dir, "remote", "get-url", "origin"],
        capture_output=True, text=True,
    )
    if remote_check.returncode != 0:
        logger.info("Adding origin remote -> %s", bare_repo)
        subprocess.run(
            ["git", "-C", workspace_dir, "remote", "add", "origin", bare_repo],
            check=True, capture_output=True, text=True,
        )

    logger.info("Pushing branch %s to bare repo", branch_name)
    try:
        subprocess.run(
            ["git", "-C", workspace_dir, "push", "origin", branch_name],
            check=True, capture_output=True, text=True,
        )
        logger.info("Push successful")
    except subprocess.CalledProcessError as e:
        logger.error("Push failed: %s", e.stderr)

    # 3. Copy search index back to Azure Files
    index_src = os.path.join(workspace_dir, ".search.db")
    if os.path.exists(index_src):
        index_dst_dir = os.path.join(WS_DATA_MOUNT, task_id)
        os.makedirs(index_dst_dir, exist_ok=True)
        index_dst = os.path.join(index_dst_dir, "search.db")
        logger.info("Copying search index back to %s", index_dst)
        shutil.copy2(index_src, index_dst)

    logger.info("Teardown complete for session %s", session_id)
