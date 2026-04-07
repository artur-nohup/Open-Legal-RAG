"""SQLite state management for sync watermarks, pending changes, and sync log."""

import json
import sqlite3
from datetime import datetime, timezone
from typing import Optional


_SCHEMA = """
CREATE TABLE IF NOT EXISTS sync_state (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS pending_changes (
    doc_id        INTEGER NOT NULL,
    doc_version   INTEGER NOT NULL,
    content_id    INTEGER,
    store_id      INTEGER,
    modify_date   TEXT,
    change_type   TEXT NOT NULL,
    metadata_json TEXT NOT NULL,
    blob_needed   INTEGER DEFAULT 1,
    blob_synced   INTEGER DEFAULT 0,
    meta_synced   INTEGER DEFAULT 0,
    created_at    TEXT DEFAULT (datetime('now')),
    PRIMARY KEY (doc_id, doc_version)
);

CREATE TABLE IF NOT EXISTS sync_log (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at   TEXT NOT NULL,
    ended_at     TEXT,
    phase        TEXT,
    docs_polled  INTEGER DEFAULT 0,
    docs_pushed  INTEGER DEFAULT 0,
    blobs_copied INTEGER DEFAULT 0,
    errors       INTEGER DEFAULT 0,
    status       TEXT DEFAULT 'running',
    error_detail TEXT
);

CREATE TABLE IF NOT EXISTS reconcile_gaps (
    doc_id    INTEGER PRIMARY KEY,
    gap_type  TEXT NOT NULL,
    fetched   INTEGER DEFAULT 0
);
"""


class StateDB:
    """Manages local SQLite state for the sync daemon."""

    def __init__(self, db_path: str):
        self.db_path = db_path
        self.conn = sqlite3.connect(db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self._init_schema()
        self._migrate_schema()

    def _init_schema(self):
        for stmt in _SCHEMA.split(";"):
            stmt = stmt.strip()
            if stmt:
                self.conn.execute(stmt)
        self.conn.commit()

    def _migrate_schema(self):
        """Add columns for error tracking (idempotent)."""
        for col in ("blob_error", "meta_error"):
            try:
                self.conn.execute(f"ALTER TABLE pending_changes ADD COLUMN {col} TEXT")
            except sqlite3.OperationalError:
                pass  # column already exists
        self.conn.commit()

    def close(self):
        self.conn.close()

    # -- Watermarks --

    def get_watermark(self, key: str) -> Optional[str]:
        row = self.conn.execute(
            "SELECT value FROM sync_state WHERE key = ?", (key,)
        ).fetchone()
        return row["value"] if row else None

    def set_watermark(self, key: str, value: str):
        self.conn.execute(
            "INSERT INTO sync_state (key, value, updated_at) VALUES (?, ?, datetime('now')) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            (key, value),
        )
        self.conn.commit()

    # -- Pending changes --

    def upsert_pending(self, doc_id: int, doc_version: int, content_id: int,
                       store_id: int, modify_date: str, change_type: str,
                       metadata: dict, blob_needed: bool):
        self.conn.execute(
            "INSERT INTO pending_changes "
            "(doc_id, doc_version, content_id, store_id, modify_date, change_type, "
            " metadata_json, blob_needed, blob_synced, meta_synced, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 0, datetime('now')) "
            "ON CONFLICT(doc_id, doc_version) DO UPDATE SET "
            "  content_id = excluded.content_id, "
            "  store_id = excluded.store_id, "
            "  modify_date = excluded.modify_date, "
            "  change_type = CASE WHEN excluded.blob_needed > pending_changes.blob_needed "
            "                     THEN excluded.change_type ELSE pending_changes.change_type END, "
            "  metadata_json = excluded.metadata_json, "
            "  blob_needed = MAX(pending_changes.blob_needed, excluded.blob_needed)",
            (doc_id, doc_version, content_id, store_id, modify_date,
             change_type, json.dumps(metadata), int(blob_needed)),
        )

    def commit(self):
        self.conn.commit()

    def pending_count(self) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) as cnt FROM pending_changes WHERE meta_synced = 0 AND meta_error IS NULL"
        ).fetchone()
        return row["cnt"]

    def oldest_pending_age_minutes(self) -> float:
        """Return age in minutes of the oldest unsynced pending change."""
        row = self.conn.execute(
            "SELECT MIN(created_at) as oldest FROM pending_changes WHERE meta_synced = 0"
        ).fetchone()
        if not row or row["oldest"] is None:
            return 0.0
        oldest = datetime.fromisoformat(row["oldest"])
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        return (now - oldest).total_seconds() / 60.0

    def get_pending_needing_blob(self, limit: int = 500) -> list[dict]:
        """Get pending changes that need blob upload (excludes permanent errors)."""
        rows = self.conn.execute(
            "SELECT doc_id, doc_version, content_id, store_id, metadata_json "
            "FROM pending_changes "
            "WHERE blob_needed = 1 AND blob_synced = 0 AND blob_error IS NULL "
            "ORDER BY doc_id LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    def mark_blob_synced(self, doc_id: int, doc_version: int):
        self.conn.execute(
            "UPDATE pending_changes SET blob_synced = 1 WHERE doc_id = ? AND doc_version = ?",
            (doc_id, doc_version),
        )

    def mark_blob_error(self, doc_id: int, doc_version: int, error: str):
        """Mark a doc with a permanent blob error (e.g. file_missing)."""
        self.conn.execute(
            "UPDATE pending_changes SET blob_error = ? WHERE doc_id = ? AND doc_version = ?",
            (error, doc_id, doc_version),
        )

    def mark_meta_error(self, doc_id: int, doc_version: int, error: str):
        """Mark a doc with a permanent metadata push error."""
        self.conn.execute(
            "UPDATE pending_changes SET meta_error = ? WHERE doc_id = ? AND doc_version = ?",
            (error, doc_id, doc_version),
        )

    def get_pending_ready_for_push(self, limit: int = 500) -> list[dict]:
        """Get pending changes ready for Azure SQL push.

        Includes rows where:
        - blob not needed and no meta error
        - blob successfully synced and no meta error
        - blob permanently failed (file_missing) — still push metadata
        """
        rows = self.conn.execute(
            "SELECT doc_id, doc_version, content_id, change_type, metadata_json, "
            "       blob_needed, blob_synced, blob_error "
            "FROM pending_changes "
            "WHERE meta_synced = 0 AND meta_error IS NULL "
            "  AND (blob_needed = 0 OR blob_synced = 1 OR blob_error IS NOT NULL) "
            "ORDER BY doc_id LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    def mark_meta_synced(self, doc_id: int, doc_version: int):
        self.conn.execute(
            "UPDATE pending_changes SET meta_synced = 1 WHERE doc_id = ? AND doc_version = ?",
            (doc_id, doc_version),
        )

    def purge_completed(self):
        """Remove fully synced entries and permanently failed rows."""
        self.conn.execute(
            "DELETE FROM pending_changes "
            "WHERE meta_synced = 1 AND (blob_needed = 0 OR blob_synced = 1 OR blob_error IS NOT NULL)"
        )
        # Also purge rows with permanent meta errors (they won't be retried)
        self.conn.execute(
            "DELETE FROM pending_changes WHERE meta_error IS NOT NULL"
        )
        self.conn.commit()

    # -- Sync log --

    def log_start(self, phase: str) -> int:
        cur = self.conn.execute(
            "INSERT INTO sync_log (started_at, phase) VALUES (datetime('now'), ?)",
            (phase,),
        )
        self.conn.commit()
        return cur.lastrowid

    def log_finish(self, log_id: int, docs_polled: int = 0, docs_pushed: int = 0,
                   blobs_copied: int = 0, errors: int = 0, status: str = "ok",
                   error_detail: str = None):
        self.conn.execute(
            "UPDATE sync_log SET ended_at = datetime('now'), docs_polled = ?, "
            "docs_pushed = ?, blobs_copied = ?, errors = ?, status = ?, error_detail = ? "
            "WHERE id = ?",
            (docs_polled, docs_pushed, blobs_copied, errors, status, error_detail, log_id),
        )
        self.conn.commit()

    # -- Reconciliation checkpointing --

    def has_pending_gaps(self) -> bool:
        """Check if there are unfetched reconciliation gaps from a previous run."""
        row = self.conn.execute(
            "SELECT COUNT(*) AS cnt FROM reconcile_gaps WHERE fetched = 0"
        ).fetchone()
        return row["cnt"] > 0

    def save_reconcile_gaps(self, missing_ids: set[int], outdated_ids: set[int],
                           stale_metadata_ids: set[int] | None = None):
        """Bulk insert gap IDs for checkpointed reconciliation."""
        self.conn.execute("DELETE FROM reconcile_gaps")
        for doc_id in missing_ids:
            self.conn.execute(
                "INSERT INTO reconcile_gaps (doc_id, gap_type) VALUES (?, 'missing')",
                (doc_id,),
            )
        for doc_id in outdated_ids:
            self.conn.execute(
                "INSERT INTO reconcile_gaps (doc_id, gap_type) VALUES (?, 'outdated')",
                (doc_id,),
            )
        for doc_id in (stale_metadata_ids or set()):
            self.conn.execute(
                "INSERT INTO reconcile_gaps (doc_id, gap_type) VALUES (?, 'stale_metadata')",
                (doc_id,),
            )
        self.conn.commit()

    def get_unfetched_gaps(self, limit: int = 500) -> list[dict]:
        """Get unfetched reconciliation gaps with their gap_type."""
        rows = self.conn.execute(
            "SELECT doc_id, gap_type FROM reconcile_gaps WHERE fetched = 0 "
            "ORDER BY doc_id LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    def mark_gaps_fetched(self, doc_ids: list[int]):
        """Mark a batch of gap IDs as fetched."""
        for doc_id in doc_ids:
            self.conn.execute(
                "UPDATE reconcile_gaps SET fetched = 1 WHERE doc_id = ?",
                (doc_id,),
            )

    def clear_reconcile_gaps(self):
        """Remove all reconciliation gap records (called when reconciliation completes)."""
        self.conn.execute("DELETE FROM reconcile_gaps")
        self.conn.commit()
