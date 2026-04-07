"""Corporate-to-Azure Document Sync Daemon.

Two-phase design to avoid waking Azure SQL unnecessarily:
  Phase 1 (poll):  Query corporate DB every 5 min, buffer in local SQLite
  Phase 2 (push):  When 50+ pending docs OR oldest pending > 15 min,
                   batch push to Azure SQL + Blob Storage

Usage:
    python -m doc_sync.main                  # normal operation
    python -m doc_sync.main --dry-run        # poll + buffer only, no Azure push
    python -m doc_sync.main --init           # initialize watermarks from Azure SQL, then exit
    python -m doc_sync.main --reconcile      # full reconciliation: find and sync gaps
    python -m doc_sync.main --reconcile --dry-run  # show gaps without syncing
    python -m doc_sync.verify                # verify naming conventions against live Azure data
    python -m doc_sync.verify --doc-id N     # verify a specific document
"""

import argparse
import fcntl
import logging
import os
import signal
import sys
import time

from .azure_sync import (
    get_all_doc_versions as azure_get_all_doc_versions,
    get_max_modify_date,
    get_max_version_date,
    push_batch,
)
from .blob_sync import BlobSyncer
from .config import Config
from .corporate_db import (
    get_all_doc_versions as corp_get_all_doc_versions,
    get_docs_by_ids,
    poll_metadata_changes,
    poll_new_versions,
)
from .state import StateDB

logger = logging.getLogger("doc_sync")

_shutdown = False


def _handle_signal(signum, frame):
    global _shutdown
    logger.info("Received signal %d, shutting down gracefully...", signum)
    _shutdown = True


def _acquire_lock(lock_file: str):
    """Acquire an exclusive lock (non-blocking). Exit if already held."""
    lock_dir = os.path.dirname(lock_file)
    os.makedirs(lock_dir, exist_ok=True)
    fd = open(lock_file, "w")
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        logger.info("Another instance is already running. Exiting.")
        sys.exit(0)
    fd.write(str(os.getpid()))
    fd.flush()
    return fd


def _init_watermarks(cfg: Config, state: StateDB):
    """Initialize watermarks from Azure SQL (first run)."""
    logger.info("Initializing watermarks from Azure SQL...")

    # Version watermark: use MAX(uploaded_at) from document_metadata
    # This ensures we skip all ~700K already-migrated docs
    max_version_date, max_version_id = get_max_version_date(cfg)
    state.set_watermark("hwm_version_date", max_version_date)
    state.set_watermark("hwm_version_id", str(max_version_id))
    logger.info("Version watermark initialized: date=%s, id=%d", max_version_date, max_version_id)

    # Modify watermark: use MAX(modify_date) from document_metadata
    max_modify_date, max_modify_id = get_max_modify_date(cfg)
    state.set_watermark("hwm_modify_date", max_modify_date)
    state.set_watermark("hwm_modify_id", str(max_modify_id))
    logger.info("Modify watermark initialized: date=%s, id=%d", max_modify_date, max_modify_id)


def _phase_poll(cfg: Config, state: StateDB) -> int:
    """Phase 1: Poll corporate DB and buffer changes in SQLite.

    Returns the number of new changes found.
    """
    log_id = state.log_start("poll")
    total = 0
    errors = 0

    try:
        # Watermark 1: New versions
        hwm_vdate = state.get_watermark("hwm_version_date")
        hwm_vid = int(state.get_watermark("hwm_version_id") or "0")

        new_versions = poll_new_versions(cfg, hwm_vdate, hwm_vid, batch_size=cfg.batch_size)
        for change in new_versions:
            state.upsert_pending(
                doc_id=change["doc_id"],
                doc_version=change["doc_version"],
                content_id=change["content_id"],
                store_id=change["store_id"],
                modify_date=change["modify_date"],
                change_type=change["change_type"],
                metadata=change["metadata"],
                blob_needed=change["blob_needed"],
            )
        state.commit()
        total += len(new_versions)

        # Advance watermark 1
        if new_versions:
            last = new_versions[-1]
            state.set_watermark("hwm_version_date", last["version_date"])
            state.set_watermark("hwm_version_id", str(last["doc_id"]))

        # Watermark 2: Metadata changes
        hwm_mdate = state.get_watermark("hwm_modify_date")
        hwm_mid = int(state.get_watermark("hwm_modify_id") or "0")

        meta_changes = poll_metadata_changes(cfg, hwm_mdate, hwm_mid, batch_size=cfg.batch_size)
        for change in meta_changes:
            state.upsert_pending(
                doc_id=change["doc_id"],
                doc_version=change["doc_version"],
                content_id=change["content_id"],
                store_id=change["store_id"],
                modify_date=change["modify_date"],
                change_type=change["change_type"],
                metadata=change["metadata"],
                blob_needed=change["blob_needed"],
            )
        state.commit()
        total += len(meta_changes)

        # Advance watermark 2
        if meta_changes:
            last = meta_changes[-1]
            state.set_watermark("hwm_modify_date", last["modify_date"])
            state.set_watermark("hwm_modify_id", str(last["doc_id"]))

        state.log_finish(log_id, docs_polled=total, errors=errors, status="ok")

    except Exception as e:
        logger.exception("Phase 1 (poll) failed")
        errors = 1
        state.log_finish(log_id, docs_polled=total, errors=errors,
                         status="error", error_detail=str(e))

    return total


def _phase_push(cfg: Config, state: StateDB, blob_syncer: BlobSyncer) -> tuple[int, int]:
    """Phase 2: Push pending changes to Azure (blobs + SQL).

    Returns (docs_pushed, blobs_copied).
    """
    log_id = state.log_start("push")
    docs_pushed = 0
    blobs_copied = 0
    errors = 0
    blob_uploaded_keys: set[str] = set()
    blob_missing_keys: set[str] = set()
    blob_file_sizes: dict[str, int] = {}

    try:
        # Step 1: Sync blobs for pending items that need it
        blob_pending = state.get_pending_needing_blob(limit=cfg.batch_size)
        if blob_pending:
            if not blob_syncer.check_smb_mount():
                logger.warning("Skipping blob sync — SMB mount not responsive")
                blob_pending = []  # skip blob loop, still try metadata push
            else:
                logger.info("Syncing %d blobs...", len(blob_pending))
            for row in blob_pending:
                import json as _json
                meta = _json.loads(row["metadata_json"])
                result = blob_syncer.sync_blob(
                    doc_id=row["doc_id"],
                    doc_version=row["doc_version"],
                    content_id=row["content_id"],
                    metadata=meta,
                )
                rk = f"{row['doc_id']}_v{row['doc_version']}"
                if result == "FILE_MISSING":
                    state.mark_blob_error(row["doc_id"], row["doc_version"], "file_missing")
                    blob_missing_keys.add(rk)
                elif result is not None:
                    blob_name, file_size = result
                    state.mark_blob_synced(row["doc_id"], row["doc_version"])
                    blob_uploaded_keys.add(rk)
                    if file_size is not None:
                        blob_file_sizes[rk] = file_size
                    blobs_copied += 1
                else:
                    errors += 1
            state.commit()

        # Step 2: MERGE into Azure SQL
        ready = state.get_pending_ready_for_push(limit=cfg.batch_size)
        if ready:
            logger.info("Pushing %d rows to Azure SQL...", len(ready))
            inserted, updated, merge_errors, failed_rks = push_batch(
                cfg, ready,
                blob_uploaded_keys=blob_uploaded_keys,
                blob_missing_keys=blob_missing_keys,
                file_sizes=blob_file_sizes,
            )
            errors += merge_errors

            # Mark successful rows
            failed_set = set(failed_rks)
            for row in ready:
                rk = f"{row['doc_id']}_v{row['doc_version']}"
                if rk in failed_set:
                    state.mark_meta_error(row["doc_id"], row["doc_version"],
                                         "merge_failed")
                else:
                    state.mark_meta_synced(row["doc_id"], row["doc_version"])
            state.commit()
            docs_pushed = len(inserted) + len(updated)

        # Step 3: Clean up completed entries
        state.purge_completed()

        status = "ok" if errors == 0 else "partial"
        state.log_finish(log_id, docs_pushed=docs_pushed, blobs_copied=blobs_copied,
                         errors=errors, status=status)

    except Exception as e:
        logger.exception("Phase 2 (push) failed")
        state.log_finish(log_id, docs_pushed=docs_pushed, blobs_copied=blobs_copied,
                         errors=errors + 1, status="error", error_detail=str(e))

    return docs_pushed, blobs_copied


def _reconcile(cfg: Config, state: StateDB, dry_run: bool = False) -> tuple[int, int]:
    """Full reconciliation: compare all doc IDs between corporate and Azure SQL.

    Discovers two types of gaps:
    - Missing: doc exists in corporate but not in Azure SQL at all
    - Outdated: doc exists in both but corporate has a newer version

    Gaps are checkpointed in the reconcile_gaps SQLite table so that
    reconciliation can resume from where it left off after a crash.

    Returns (missing_count, outdated_count).
    """
    log_id = state.log_start("reconcile")

    try:
        # Check for unfinished reconciliation from a previous run
        has_pending_gaps = state.has_pending_gaps()
        if has_pending_gaps:
            logger.info("Resuming previous reconciliation (unfetched gaps found)...")
            if dry_run:
                logger.info(
                    "Reconciliation dry-run: checkpointed gaps exist; "
                    "skipping resume to keep dry-run read-only"
                )
                state.log_finish(log_id, status="dry_run")
                return 0, 0
            missing_count = 0
            outdated_count = 0
        else:
            # Step 1: Scan both databases (~15-45 seconds total)
            logger.info("Reconciliation: scanning corporate DB...")
            corp_versions = corp_get_all_doc_versions(cfg)

            logger.info("Reconciliation: scanning Azure SQL...")
            azure_versions = azure_get_all_doc_versions(cfg)

            # Step 2: Set comparison
            corp_ids = set(corp_versions.keys())
            azure_ids = set(azure_versions.keys())

            missing_ids = corp_ids - azure_ids
            def _cmp(v):
                """Normalize for safe tuple comparison: None→"", truncate date to seconds."""
                return (v[0], (v[1] or "")[:19])

            outdated_ids = {
                doc_id for doc_id in corp_ids & azure_ids
                if _cmp(corp_versions[doc_id]) > _cmp(azure_versions[doc_id])
            }

            gap_ids = missing_ids | outdated_ids
            missing_count = len(missing_ids)
            outdated_count = len(outdated_ids)

            logger.info(
                "Reconciliation: %d corporate, %d in Azure SQL, %d missing, %d outdated",
                len(corp_ids), len(azure_ids), missing_count, outdated_count,
            )

            if not gap_ids:
                logger.info("Reconciliation: no gaps found — databases are in sync")
                state.log_finish(log_id, docs_polled=len(corp_ids), status="ok")
                return 0, 0

            if dry_run:
                sample = sorted(gap_ids)[:20]
                for doc_id in sample:
                    corp_v = corp_versions[doc_id]
                    azure_v = azure_versions.get(doc_id)
                    status = "MISSING" if doc_id in missing_ids else f"OUTDATED (azure=v{azure_v}, corp=v{corp_v})"
                    logger.info("  gap: doc_id=%d %s", doc_id, status)
                if len(gap_ids) > 20:
                    logger.info("  ... and %d more gaps", len(gap_ids) - 20)
                state.log_finish(log_id, docs_polled=len(corp_ids), status="dry_run")
                return missing_count, outdated_count

            # Checkpoint gap IDs to SQLite for crash recovery
            state.save_reconcile_gaps(missing_ids, outdated_ids)
            logger.info("Reconciliation: checkpointed %d gap IDs", len(gap_ids))

        # Step 3: Fetch metadata in batches (checkpointed)
        total_fetched = 0
        while True:
            gap_rows = state.get_unfetched_gaps(limit=cfg.batch_size)
            if not gap_rows:
                break
            gap_batch = [r["doc_id"] for r in gap_rows]
            gap_docs = get_docs_by_ids(cfg, gap_batch)
            for change in gap_docs:
                state.upsert_pending(
                    doc_id=change["doc_id"],
                    doc_version=change["doc_version"],
                    content_id=change["content_id"],
                    store_id=change["store_id"],
                    modify_date=change["modify_date"],
                    change_type=change["change_type"],
                    metadata=change["metadata"],
                    blob_needed=change["blob_needed"],
                )
            state.mark_gaps_fetched(gap_batch)
            state.commit()
            total_fetched += len(gap_docs)
            logger.info("Reconciliation: fetched %d docs (%d total so far)",
                         len(gap_docs), total_fetched)

        state.clear_reconcile_gaps()

        logger.info("Reconciliation: buffered %d docs for sync (%d missing, %d outdated)",
                     total_fetched, missing_count, outdated_count)
        state.log_finish(log_id, docs_polled=total_fetched, docs_pushed=total_fetched, status="ok")
        return missing_count, outdated_count

    except Exception as e:
        logger.exception("Reconciliation failed")
        state.log_finish(log_id, status="error", error_detail=str(e))
        return 0, 0


def _should_push(state: StateDB, cfg: Config) -> bool:
    """Decide whether to trigger a push cycle."""
    pending = state.pending_count()
    if pending == 0:
        return False
    if pending >= cfg.push_threshold_docs:
        logger.info("Push trigger: %d pending >= %d threshold", pending, cfg.push_threshold_docs)
        return True
    age = state.oldest_pending_age_minutes()
    if age >= cfg.push_threshold_age_minutes:
        logger.info("Push trigger: oldest pending %.1f min >= %d min threshold",
                     age, cfg.push_threshold_age_minutes)
        return True
    return False


def main():
    parser = argparse.ArgumentParser(description="Corporate-to-Azure Document Sync Daemon")
    parser.add_argument("--dry-run", action="store_true", help="Poll + buffer only, no Azure push")
    parser.add_argument("--init", action="store_true", help="Initialize watermarks from Azure SQL, then exit")
    parser.add_argument("--once", action="store_true", help="Run one poll+push cycle, then exit")
    parser.add_argument("--reconcile", action="store_true",
                        help="Full reconciliation: scan both DBs, find gaps, sync them. "
                             "Combine with --dry-run to only report gaps.")
    args = parser.parse_args()

    # Logging
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    cfg = Config()
    if args.dry_run:
        cfg.dry_run = True

    # Load secrets from Key Vault
    cfg.load_secrets()

    # Ensure state directory exists
    os.makedirs(os.path.dirname(cfg.state_db_path), exist_ok=True)

    # Acquire exclusive lock
    lock_fd = _acquire_lock(cfg.lock_file)

    # Open state DB
    state = StateDB(cfg.state_db_path)

    # Signal handlers for graceful shutdown
    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    try:
        # Init mode: set watermarks from Azure SQL and exit
        if args.init:
            _init_watermarks(cfg, state)
            logger.info("Watermarks initialized. Exiting.")
            return

        # Reconcile mode: full scan, find gaps, push them
        if args.reconcile:
            missing, outdated = _reconcile(cfg, state, dry_run=cfg.dry_run)
            if cfg.dry_run or (missing == 0 and outdated == 0):
                logger.info("Reconciliation complete. Exiting.")
                return
            # Push all buffered gaps through the normal pipeline
            blob_syncer = BlobSyncer(cfg)
            pending = state.pending_count()
            logger.info("Reconciliation: pushing %d buffered gaps...", pending)
            while state.pending_count() > 0 and not _shutdown:
                docs, blobs = _phase_push(cfg, state, blob_syncer)
                logger.info("Reconciliation push: %d docs, %d blobs (%d remaining)",
                            docs, blobs, state.pending_count())
                if docs == 0 and blobs == 0:
                    # No progress — blob failures or Azure SQL issues, break to avoid spinning
                    logger.warning("Reconciliation: no progress in push cycle, stopping")
                    break
            logger.info("Reconciliation complete. Exiting.")
            return

        # Check if watermarks need initialization
        if state.get_watermark("hwm_version_date") is None:
            logger.info("No watermarks found — initializing from Azure SQL")
            _init_watermarks(cfg, state)

        # Create blob syncer (only if not dry-run)
        blob_syncer = None if cfg.dry_run else BlobSyncer(cfg)

        logger.info("Sync daemon started (dry_run=%s, poll=%ds)", cfg.dry_run, cfg.poll_interval)

        while not _shutdown:
            # Phase 1: Poll
            found = _phase_poll(cfg, state)
            if found > 0:
                logger.info("Polled %d changes, %d total pending", found, state.pending_count())

            # Phase 2: Push (conditional)
            if not cfg.dry_run and _should_push(state, cfg):
                docs, blobs = _phase_push(cfg, state, blob_syncer)
                logger.info("Pushed %d docs, %d blobs", docs, blobs)

            if args.once:
                break

            # Sleep with interruptibility (check every second)
            for _ in range(cfg.poll_interval):
                if _shutdown:
                    break
                time.sleep(1)

    finally:
        state.close()
        lock_fd.close()
        logger.info("Sync daemon stopped.")


if __name__ == "__main__":
    main()
