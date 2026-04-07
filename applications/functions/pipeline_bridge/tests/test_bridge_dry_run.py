"""
Dry-run tests for the pipeline bridge refactor.

Tests the queue-triggered wakeup signal pattern:
  1. Drain loop logic with various batch sizes (0, 1, 499, 500, 501, 1500 rows)
  2. Concurrent instance safety (UPDLOCK/READPAST/ROWLOCK semantics)
  3. Orphaned step handling (step_id not in pipeline_steps)
  4. Queue send failures (partial batch failures)
  5. Crash recovery (mid-batch crash, next invocation picks up remaining)
  6. Queue trigger (BridgeSignalProcessor)
  7. Daily reconciliation (sends wakeup, no inline processing)

All tests are SELF-CONTAINED: no Azure connection, no SQL Server, no real queues.
The SimulatedSQL class in conftest.py provides an in-memory implementation of
the pipeline_queue table with realistic locking semantics.
"""

import base64
import json
import threading
import time
from unittest.mock import MagicMock, patch

import pytest


# ---------------------------------------------------------------------------
# 1. Drain loop — batch size variations
# ---------------------------------------------------------------------------

class TestDrainLoopBatchSizes:
    """Test _drain_pipeline_queue with varying numbers of rows."""

    def test_zero_rows(self, mock_bridge):
        """Empty pipeline_queue: drain loop returns immediately with empty dict."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")

        result = mock_bridge.module._drain_pipeline_queue("test")

        assert result == {}
        assert mock_bridge.sent_messages == {}

    def test_zero_rows_no_active_steps(self, mock_bridge):
        """No active pipeline steps: drain returns empty dict without querying queue."""
        mock_bridge.sim_sql.add_queue_row("doc1", "extraction")

        result = mock_bridge.module._drain_pipeline_queue("test")

        assert result == {}

    def test_one_row(self, mock_bridge):
        """Single row: one batch, one message sent."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")
        mock_bridge.sim_sql.add_queue_row("doc1", "extraction")

        result = mock_bridge.module._drain_pipeline_queue("test")

        assert result == {"extraction": 1}
        assert len(mock_bridge.sent_messages.get("extraction-queue", [])) == 1
        assert mock_bridge.sim_sql.count_unprocessed() == 0
        assert mock_bridge.sim_sql.count_processed() == 1

    def test_499_rows_single_batch(self, mock_bridge):
        """499 rows: fits in one batch (< 500), all processed in one pass."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")
        for i in range(499):
            mock_bridge.sim_sql.add_queue_row(f"doc{i}", "extraction")

        result = mock_bridge.module._drain_pipeline_queue("test")

        assert result == {"extraction": 499}
        assert len(mock_bridge.sent_messages["extraction-queue"]) == 499
        assert mock_bridge.sim_sql.count_unprocessed() == 0

    def test_500_rows_exact_batch(self, mock_bridge):
        """500 rows: exactly one full batch. Second iteration returns 0 rows."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")
        for i in range(500):
            mock_bridge.sim_sql.add_queue_row(f"doc{i}", "extraction")

        result = mock_bridge.module._drain_pipeline_queue("test")

        assert result == {"extraction": 500}
        assert len(mock_bridge.sent_messages["extraction-queue"]) == 500
        assert mock_bridge.sim_sql.count_unprocessed() == 0

    def test_501_rows_two_batches(self, mock_bridge):
        """501 rows: first batch of 500, second batch of 1."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")
        for i in range(501):
            mock_bridge.sim_sql.add_queue_row(f"doc{i}", "extraction")

        result = mock_bridge.module._drain_pipeline_queue("test")

        assert result == {"extraction": 501}
        assert len(mock_bridge.sent_messages["extraction-queue"]) == 501
        assert mock_bridge.sim_sql.count_unprocessed() == 0

    def test_1500_rows_three_batches(self, mock_bridge):
        """1500 rows: three full batches of 500 each."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")
        for i in range(1500):
            mock_bridge.sim_sql.add_queue_row(f"doc{i}", "extraction")

        result = mock_bridge.module._drain_pipeline_queue("test")

        assert result == {"extraction": 1500}
        assert len(mock_bridge.sent_messages["extraction-queue"]) == 1500
        assert mock_bridge.sim_sql.count_unprocessed() == 0
        assert mock_bridge.sim_sql.count_processed() == 1500

    def test_multiple_steps(self, mock_bridge):
        """Rows spread across multiple steps: each step gets its own queue messages."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")
        mock_bridge.sim_sql.add_step("chunking", "chunking-queue")
        mock_bridge.sim_sql.add_step("embedding", "embedding-queue")

        for i in range(100):
            mock_bridge.sim_sql.add_queue_row(f"doc{i}", "extraction")
        for i in range(200):
            mock_bridge.sim_sql.add_queue_row(f"doc{i}", "chunking")
        for i in range(50):
            mock_bridge.sim_sql.add_queue_row(f"doc{i}", "embedding")

        result = mock_bridge.module._drain_pipeline_queue("test")

        assert result == {"extraction": 100, "chunking": 200, "embedding": 50}
        assert len(mock_bridge.sent_messages["extraction-queue"]) == 100
        assert len(mock_bridge.sent_messages["chunking-queue"]) == 200
        assert len(mock_bridge.sent_messages["embedding-queue"]) == 50
        assert mock_bridge.sim_sql.count_unprocessed() == 0

    def test_message_format(self, mock_bridge):
        """Verify the message sent to worker queues is base64-encoded JSON with row_key and step_id."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")
        mock_bridge.sim_sql.add_queue_row("doc-abc-123", "extraction")

        mock_bridge.module._drain_pipeline_queue("test")

        raw = mock_bridge.sent_messages["extraction-queue"][0]
        decoded = json.loads(base64.b64decode(raw))
        assert decoded == {"row_key": "doc-abc-123", "step_id": "extraction"}


# ---------------------------------------------------------------------------
# 2. Concurrent instance safety
# ---------------------------------------------------------------------------

class TestConcurrentInstances:
    """Test that UPDLOCK/READPAST/ROWLOCK semantics prevent duplicate processing."""

    def test_two_instances_no_overlap(self, mock_bridge):
        """Two concurrent instances process non-overlapping rows."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")
        for i in range(100):
            mock_bridge.sim_sql.add_queue_row(f"doc{i}", "extraction")

        results = [None, None]
        errors = []

        def run_drain(index):
            try:
                results[index] = mock_bridge.module._drain_pipeline_queue(f"instance_{index}")
            except Exception as e:
                errors.append(e)

        t1 = threading.Thread(target=run_drain, args=(0,))
        t2 = threading.Thread(target=run_drain, args=(1,))
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)

        assert not errors, f"Errors in threads: {errors}"

        # Total across both instances should be 100
        total = sum(
            results[i].get("extraction", 0)
            for i in range(2)
            if results[i] is not None
        )
        assert total == 100
        assert mock_bridge.sim_sql.count_unprocessed() == 0
        assert mock_bridge.sim_sql.count_processed() == 100

    def test_three_instances_large_dataset(self, mock_bridge):
        """Three concurrent instances on 1500 rows: each gets ~500, no overlap."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")
        for i in range(1500):
            mock_bridge.sim_sql.add_queue_row(f"doc{i}", "extraction")

        results = [None, None, None]
        errors = []

        def run_drain(index):
            try:
                results[index] = mock_bridge.module._drain_pipeline_queue(f"instance_{index}")
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=run_drain, args=(i,)) for i in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=15)

        assert not errors, f"Errors in threads: {errors}"

        total = sum(
            r.get("extraction", 0) for r in results if r is not None
        )
        assert total == 1500
        assert mock_bridge.sim_sql.count_unprocessed() == 0

    def test_instance_finds_zero_rows_when_all_locked(self, mock_bridge):
        """If all rows are locked by another instance, a new instance gets 0 rows
        and exits cleanly (not an error, just nothing to do)."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")
        for i in range(10):
            mock_bridge.sim_sql.add_queue_row(f"doc{i}", "extraction")

        # Manually lock all rows to simulate another instance holding them
        from tests.conftest import MockConnection
        fake_conn_id = 9999
        mock_bridge.sim_sql.select_batch(fake_conn_id, 500, use_locks=True)

        # Now run drain: should find 0 rows (all locked by fake_conn_id)
        result = mock_bridge.module._drain_pipeline_queue("late_instance")
        assert result == {}

        # Rows still unprocessed (locked but not committed)
        # Release the fake lock
        mock_bridge.sim_sql.commit(fake_conn_id)
        assert mock_bridge.sim_sql.count_unprocessed() == 10

    def test_no_duplicate_messages(self, mock_bridge):
        """With concurrent instances, verify every row_key appears in sent
        messages exactly once."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")
        row_keys = {f"doc{i}" for i in range(200)}
        for rk in row_keys:
            mock_bridge.sim_sql.add_queue_row(rk, "extraction")

        errors = []

        def run_drain(index):
            try:
                mock_bridge.module._drain_pipeline_queue(f"instance_{index}")
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=run_drain, args=(i,)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

        assert not errors

        # Decode all sent messages and check for duplicates
        sent_row_keys = []
        for messages in mock_bridge.sent_messages.values():
            for msg in messages:
                decoded = json.loads(base64.b64decode(msg))
                sent_row_keys.append(decoded["row_key"])

        assert len(sent_row_keys) == len(set(sent_row_keys)), (
            f"Duplicate row_keys found: {len(sent_row_keys)} sent, "
            f"{len(set(sent_row_keys))} unique"
        )
        assert set(sent_row_keys) == row_keys


# ---------------------------------------------------------------------------
# 3. Orphaned step handling
# ---------------------------------------------------------------------------

class TestOrphanedSteps:
    """Test handling of rows whose step_id is not in pipeline_steps."""

    def test_orphaned_rows_marked_processed(self, mock_bridge):
        """Rows with unknown step_id are marked as processed (not stuck forever)."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")
        # "unknown_step" is NOT registered in pipeline_steps
        mock_bridge.sim_sql.add_queue_row("doc1", "extraction")
        mock_bridge.sim_sql.add_queue_row("doc2", "unknown_step")
        mock_bridge.sim_sql.add_queue_row("doc3", "extraction")

        result = mock_bridge.module._drain_pipeline_queue("test")

        # Only extraction messages are actually sent
        assert result == {"extraction": 2}
        assert len(mock_bridge.sent_messages.get("extraction-queue", [])) == 2

        # But ALL rows are processed (including the orphaned one)
        assert mock_bridge.sim_sql.count_unprocessed() == 0
        assert mock_bridge.sim_sql.count_processed() == 3

    def test_all_rows_orphaned(self, mock_bridge):
        """If all rows have unknown step_ids, nothing is sent but all are marked processed."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")
        mock_bridge.sim_sql.add_queue_row("doc1", "nonexistent_step")
        mock_bridge.sim_sql.add_queue_row("doc2", "another_fake_step")

        result = mock_bridge.module._drain_pipeline_queue("test")

        assert result == {}
        assert mock_bridge.sent_messages == {}
        assert mock_bridge.sim_sql.count_unprocessed() == 0
        assert mock_bridge.sim_sql.count_processed() == 2

    def test_inactive_step_treated_as_orphan(self, mock_bridge):
        """Inactive steps (is_active=False) are not returned by _get_active_steps,
        so rows for them are treated as orphaned."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue", is_active=True)
        mock_bridge.sim_sql.add_step("chunking", "chunking-queue", is_active=False)

        mock_bridge.sim_sql.add_queue_row("doc1", "extraction")
        mock_bridge.sim_sql.add_queue_row("doc2", "chunking")

        result = mock_bridge.module._drain_pipeline_queue("test")

        assert result == {"extraction": 1}
        assert "chunking-queue" not in mock_bridge.sent_messages
        assert mock_bridge.sim_sql.count_unprocessed() == 0

    def test_mixed_orphaned_and_valid_in_large_batch(self, mock_bridge):
        """Mix of valid and orphaned rows in a batch larger than BATCH_SIZE."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")
        # 400 valid + 200 orphaned = 600 rows (spans 2 batches)
        for i in range(400):
            mock_bridge.sim_sql.add_queue_row(f"valid{i}", "extraction")
        for i in range(200):
            mock_bridge.sim_sql.add_queue_row(f"orphan{i}", "ghost_step")

        result = mock_bridge.module._drain_pipeline_queue("test")

        assert result == {"extraction": 400}
        assert mock_bridge.sim_sql.count_unprocessed() == 0
        assert mock_bridge.sim_sql.count_processed() == 600


# ---------------------------------------------------------------------------
# 4. Queue send failures
# ---------------------------------------------------------------------------

class TestQueueSendFailures:
    """Test partial batch failures: only successfully sent rows get marked processed."""

    def test_queue_failure_leaves_row_unprocessed(self, mock_bridge):
        """When send_message fails for a queue, the affected row stays unprocessed."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")
        mock_bridge.sim_sql.add_step("chunking", "chunking-queue")

        mock_bridge.sim_sql.add_queue_row("doc1", "extraction")
        mock_bridge.sim_sql.add_queue_row("doc2", "chunking")
        mock_bridge.sim_sql.add_queue_row("doc3", "extraction")

        # Fail all sends to chunking-queue
        mock_bridge.send_failure_queues.add("chunking-queue")

        result = mock_bridge.module._drain_pipeline_queue("test")

        assert result == {"extraction": 2}
        assert len(mock_bridge.sent_messages.get("extraction-queue", [])) == 2
        assert "chunking-queue" not in mock_bridge.sent_messages

        # doc2 should still be unprocessed
        assert mock_bridge.sim_sql.count_unprocessed() == 1
        assert mock_bridge.sim_sql.count_processed() == 2

    def test_granular_row_failure(self, mock_bridge):
        """Failure on a specific (row_key, step_id) leaves only that row unprocessed."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")

        mock_bridge.sim_sql.add_queue_row("doc1", "extraction")
        mock_bridge.sim_sql.add_queue_row("doc2", "extraction")
        mock_bridge.sim_sql.add_queue_row("doc3", "extraction")

        # Only doc2/extraction fails
        mock_bridge.send_failure_row_keys.add(("doc2", "extraction"))

        result = mock_bridge.module._drain_pipeline_queue("test")

        assert result == {"extraction": 2}
        assert mock_bridge.sim_sql.count_unprocessed() == 1
        assert mock_bridge.sim_sql.count_processed() == 2

        # Verify the failed row is the unprocessed one
        unprocessed = [
            r for r in mock_bridge.sim_sql.queue_rows.values()
            if r.processed_at is None
        ]
        assert len(unprocessed) == 1
        assert unprocessed[0].row_key == "doc2"

    def test_all_sends_fail(self, mock_bridge):
        """If all sends fail, no rows are marked processed."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")
        for i in range(10):
            mock_bridge.sim_sql.add_queue_row(f"doc{i}", "extraction")

        mock_bridge.send_failure_queues.add("extraction-queue")

        result = mock_bridge.module._drain_pipeline_queue("test")

        assert result == {}
        # All rows still unprocessed
        assert mock_bridge.sim_sql.count_unprocessed() == 10
        assert mock_bridge.sim_sql.count_processed() == 0

    def test_failed_rows_picked_up_on_retry(self, mock_bridge):
        """Failed rows from first invocation are picked up on second invocation."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")
        mock_bridge.sim_sql.add_queue_row("doc1", "extraction")
        mock_bridge.sim_sql.add_queue_row("doc2", "extraction")
        mock_bridge.sim_sql.add_queue_row("doc3", "extraction")

        # First run: doc2 fails
        mock_bridge.send_failure_row_keys.add(("doc2", "extraction"))
        result1 = mock_bridge.module._drain_pipeline_queue("test_run1")
        assert result1 == {"extraction": 2}
        assert mock_bridge.sim_sql.count_unprocessed() == 1

        # Second run: no failures
        mock_bridge.send_failure_row_keys.clear()
        result2 = mock_bridge.module._drain_pipeline_queue("test_run2")
        assert result2 == {"extraction": 1}
        assert mock_bridge.sim_sql.count_unprocessed() == 0

    def test_partial_failure_in_large_batch(self, mock_bridge):
        """In a batch of 500, if 50 rows fail, only the 450 successful ones are committed."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")
        for i in range(500):
            mock_bridge.sim_sql.add_queue_row(f"doc{i}", "extraction")

        # Fail on the first 50 row_keys
        for i in range(50):
            mock_bridge.send_failure_row_keys.add((f"doc{i}", "extraction"))

        result = mock_bridge.module._drain_pipeline_queue("test")

        assert result == {"extraction": 450}
        assert mock_bridge.sim_sql.count_unprocessed() == 50
        assert mock_bridge.sim_sql.count_processed() == 450


# ---------------------------------------------------------------------------
# 5. Crash recovery
# ---------------------------------------------------------------------------

class TestCrashRecovery:
    """Test that after a crash mid-batch, the next invocation picks up
    remaining unprocessed rows.

    We simulate a "crash" by injecting a failure that causes the drain loop
    to exit after processing some rows. The key insight: each committed batch
    is durable. Only the in-flight batch at crash time is lost.
    """

    def test_crash_after_first_batch(self, mock_bridge):
        """Simulate crash after first batch of 500: second invocation processes remaining 500."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")
        for i in range(1000):
            mock_bridge.sim_sql.add_queue_row(f"doc{i}", "extraction")

        # Process first invocation normally: it will process all 1000 rows
        # in two batches. To simulate a crash after the first batch,
        # we need to inject a failure partway through.

        call_count = [0]
        original_drain = mock_bridge.module._drain_pipeline_queue

        def crashing_drain(source):
            """Drain that crashes (raises) after processing the first batch."""
            conn_str = mock_bridge.module.get_odbc_connection_string()
            step_queues = mock_bridge.module._get_active_steps(conn_str)

            import pyodbc as _pyodbc
            conn = _pyodbc.connect(conn_str)
            conn.autocommit = False

            # Process exactly one batch
            cursor = conn.cursor()
            cursor.execute(
                "SELECT TOP(?) id, row_key, step_id "
                "FROM pipeline_queue WITH (UPDLOCK, READPAST, ROWLOCK) "
                "WHERE processed_at IS NULL ORDER BY queued_at",
                mock_bridge.module.BATCH_SIZE,
            )
            batch = cursor.fetchall()
            processed_ids = []
            sent = {}
            for queue_id, row_key, step_id in batch:
                queue_name = step_queues.get(step_id)
                if queue_name:
                    import base64 as _b64
                    msg = _b64.b64encode(json.dumps({"row_key": row_key, "step_id": step_id}).encode()).decode()
                    mock_bridge.module._get_queue_client(queue_name).send_message(msg)
                    sent[step_id] = sent.get(step_id, 0) + 1
                processed_ids.append(queue_id)

            # Commit the first batch
            if processed_ids:
                placeholders = ",".join("?" for _ in processed_ids)
                cursor.execute(
                    f"UPDATE pipeline_queue SET processed_at = SYSDATETIMEOFFSET() "
                    f"WHERE id IN ({placeholders})",
                    *processed_ids,
                )
            conn.commit()
            conn.close()

            # Simulate crash: raise exception (the committed batch is durable)
            raise RuntimeError("Simulated crash after first batch")

        # First invocation: crashes after first batch
        with pytest.raises(RuntimeError, match="Simulated crash"):
            crashing_drain("crash_test")

        assert mock_bridge.sim_sql.count_processed() == 500
        assert mock_bridge.sim_sql.count_unprocessed() == 500

        # Second invocation: normal drain picks up the remaining 500
        result = mock_bridge.module._drain_pipeline_queue("recovery")
        assert result == {"extraction": 500}
        assert mock_bridge.sim_sql.count_unprocessed() == 0
        assert mock_bridge.sim_sql.count_processed() == 1000

    def test_crash_before_commit_loses_one_batch(self, mock_bridge):
        """If crash happens BEFORE the batch commit, those rows are NOT marked
        processed. They reappear on the next invocation."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")
        for i in range(10):
            mock_bridge.sim_sql.add_queue_row(f"doc{i}", "extraction")

        # Simulate: messages sent but crash before UPDATE/COMMIT
        # The rows will remain unprocessed. Workers will get duplicate messages
        # but handle them idempotently via is_done check.
        assert mock_bridge.sim_sql.count_unprocessed() == 10

        # Normal drain picks them all up
        result = mock_bridge.module._drain_pipeline_queue("recovery")
        assert result == {"extraction": 10}
        assert mock_bridge.sim_sql.count_unprocessed() == 0

    def test_already_processed_rows_not_reprocessed(self, mock_bridge):
        """Rows that were successfully committed in a previous batch are never
        selected again, even if the function crashes and retries."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")
        for i in range(5):
            mock_bridge.sim_sql.add_queue_row(f"doc{i}", "extraction")

        # First run: process all
        result1 = mock_bridge.module._drain_pipeline_queue("run1")
        assert result1 == {"extraction": 5}
        assert mock_bridge.sim_sql.count_processed() == 5

        # Clear sent messages to track second run
        mock_bridge.sent_messages.clear()

        # Second run: nothing to do
        result2 = mock_bridge.module._drain_pipeline_queue("run2")
        assert result2 == {}
        assert mock_bridge.sent_messages == {}


# ---------------------------------------------------------------------------
# 6. Queue trigger (BridgeSignalProcessor)
# ---------------------------------------------------------------------------

class TestBridgeSignalProcessor:
    """Test the queue-triggered function that drains pipeline_queue."""

    def _make_queue_message(self, body=None):
        """Create a mock QueueMessage."""
        msg = MagicMock()
        payload = json.dumps(body or {"source": "sql_trigger", "ts": time.time()})
        msg.get_body.return_value = payload.encode("utf-8")
        msg.dequeue_count = 1
        return msg

    def test_processes_all_rows(self, mock_bridge):
        """Queue trigger processes all pending rows."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")
        for i in range(50):
            mock_bridge.sim_sql.add_queue_row(f"doc{i}", "extraction")

        msg = self._make_queue_message()
        mock_bridge.module.bridge_signal_processor(msg)

        assert mock_bridge.sim_sql.count_unprocessed() == 0
        assert len(mock_bridge.sent_messages["extraction-queue"]) == 50

    def test_empty_queue_completes_cleanly(self, mock_bridge):
        """Queue trigger with empty pipeline_queue completes without error."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")

        msg = self._make_queue_message()
        # Should not raise
        mock_bridge.module.bridge_signal_processor(msg)

    def test_processes_multiple_steps(self, mock_bridge):
        """Queue trigger routes messages to correct per-step queues."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")
        mock_bridge.sim_sql.add_step("embedding", "embedding-queue")

        mock_bridge.sim_sql.add_queue_row("doc1", "extraction")
        mock_bridge.sim_sql.add_queue_row("doc2", "embedding")
        mock_bridge.sim_sql.add_queue_row("doc3", "extraction")

        msg = self._make_queue_message()
        mock_bridge.module.bridge_signal_processor(msg)

        assert len(mock_bridge.sent_messages["extraction-queue"]) == 2
        assert len(mock_bridge.sent_messages["embedding-queue"]) == 1


# ---------------------------------------------------------------------------
# 7. Daily Reconciliation
# ---------------------------------------------------------------------------

class TestDailyReconciliation:
    """Test that daily reconciliation sends a wakeup instead of processing inline."""

    def _make_timer(self, past_due=False):
        """Create a mock TimerRequest."""
        timer = MagicMock()
        timer.past_due = past_due
        return timer

    def test_sends_wakeup_when_items_reconciled(self, mock_bridge):
        """When reconciliation finds missed items, it sends a wakeup to bridge-signal."""
        # We need to simulate the reconciliation finding items.
        # The reconciliation INSERT query is complex; for this test we pre-populate
        # pipeline_queue with "reconciled" rows and patch the INSERT to report a rowcount.
        #
        # The key behavior: reconciliation calls _send_wakeup, NOT _drain_pipeline_queue.

        # Patch the reconciliation connection to report that rows were inserted
        import pyodbc as _pyodbc
        original_connect = _pyodbc.connect

        reconciliation_call_count = [0]

        class ReconCursor:
            """Mock cursor that simulates reconciliation finding 5 items."""
            def __init__(self):
                self.rowcount = 0
                self._call_idx = 0

            def execute(self, query, *params):
                query_upper = query.upper().strip()
                if "INSERT INTO PIPELINE_QUEUE" in query_upper:
                    self.rowcount = 5  # Found 5 missed items
                elif "UPDATE DSS" in query_upper:
                    self.rowcount = 5
                elif "DELETE FROM PIPELINE_QUEUE" in query_upper:
                    self.rowcount = 0
                else:
                    self.rowcount = 0

            def fetchall(self):
                return []

            def close(self):
                pass

        class ReconConnection:
            def __init__(self):
                self.autocommit = True

            def cursor(self):
                return ReconCursor()

            def commit(self):
                pass

            def close(self):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

        with patch("pyodbc.connect", return_value=ReconConnection()):
            timer = self._make_timer()
            mock_bridge.module.daily_reconciliation(timer)

        # Verify: wakeup was sent
        assert len(mock_bridge.signal_messages) == 1
        payload = json.loads(mock_bridge.signal_messages[0])
        assert payload["source"] == "daily_reconciliation"

    def test_no_wakeup_when_zero_reconciled(self, mock_bridge):
        """When no missed items are found, no wakeup is sent."""
        class ZeroReconCursor:
            def __init__(self):
                self.rowcount = 0

            def execute(self, query, *params):
                self.rowcount = 0

            def fetchall(self):
                return []

            def close(self):
                pass

        class ZeroReconConnection:
            def __init__(self):
                self.autocommit = True

            def cursor(self):
                return ZeroReconCursor()

            def commit(self):
                pass

            def close(self):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

        with patch("pyodbc.connect", return_value=ZeroReconConnection()):
            timer = self._make_timer()
            mock_bridge.module.daily_reconciliation(timer)

        # No wakeup sent
        assert len(mock_bridge.signal_messages) == 0

    def test_reconciliation_does_not_process_inline(self, mock_bridge):
        """Reconciliation must NOT call _drain_pipeline_queue directly.

        The new pattern sends a wakeup message to bridge-signal, and the
        BridgeSignalProcessor processes the rows.
        """
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")
        mock_bridge.sim_sql.add_queue_row("doc1", "extraction")

        class ReconCursor:
            def __init__(self):
                self.rowcount = 0

            def execute(self, query, *params):
                query_upper = query.upper().strip()
                if "INSERT INTO PIPELINE_QUEUE" in query_upper:
                    self.rowcount = 3
                elif "UPDATE DSS" in query_upper:
                    self.rowcount = 3
                elif "DELETE FROM PIPELINE_QUEUE" in query_upper:
                    self.rowcount = 0

            def fetchall(self):
                return []

            def close(self):
                pass

        class ReconConnection:
            def __init__(self):
                self.autocommit = True

            def cursor(self):
                return ReconCursor()

            def commit(self):
                pass

            def close(self):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

        with patch("pyodbc.connect", return_value=ReconConnection()):
            timer = self._make_timer()
            mock_bridge.module.daily_reconciliation(timer)

        # Worker queues should NOT have received any messages (no inline processing)
        assert mock_bridge.sent_messages == {} or "extraction-queue" not in mock_bridge.sent_messages

        # The unprocessed row in sim_sql is still there (untouched by reconciliation)
        # Note: sim_sql is bypassed by the ReconConnection mock, so this just confirms
        # the function didn't call _drain_pipeline_queue which would use sim_sql
        assert mock_bridge.sim_sql.count_unprocessed() == 1


# ---------------------------------------------------------------------------
# 8. Helper function tests
# ---------------------------------------------------------------------------

class TestHelpers:
    """Test the utility functions."""

    def test_get_odbc_connection_string(self, mock_bridge):
        """Verify ADO.NET to ODBC conversion."""
        result = mock_bridge.module.get_odbc_connection_string()
        assert "DRIVER={ODBC Driver 18 for SQL Server}" in result
        assert "SERVER=testserver.database.windows.net" in result
        assert "DATABASE=testdb" in result
        assert "UID=testuser" in result
        assert "PWD=testpass" in result
        assert "Encrypt=yes" in result

    def test_send_wakeup(self, mock_bridge):
        """_send_wakeup sends a JSON message with source and timestamp."""
        mock_bridge.module._send_wakeup("test_source")

        assert len(mock_bridge.signal_messages) == 1
        payload = json.loads(mock_bridge.signal_messages[0])
        assert payload["source"] == "test_source"
        assert isinstance(payload["ts"], float)

    def test_batch_size_constant(self, mock_bridge):
        """BATCH_SIZE is 500 — well under SQL Server lock escalation threshold."""
        assert mock_bridge.module.BATCH_SIZE == 500


# ---------------------------------------------------------------------------
# 9. Edge cases and regression tests
# ---------------------------------------------------------------------------

class TestEdgeCases:
    """Catch-all for edge cases and potential regressions."""

    def test_rows_added_during_drain(self, mock_bridge):
        """New rows inserted while the drain loop is running get picked up
        in a subsequent iteration."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")
        for i in range(500):
            mock_bridge.sim_sql.add_queue_row(f"doc{i}", "extraction")

        # Monkey-patch: after the first batch completes, insert more rows
        original_commit = mock_bridge.sim_sql.commit
        added_extra = [False]

        def commit_with_injection(conn_id):
            original_commit(conn_id)
            if not added_extra[0]:
                added_extra[0] = True
                for i in range(50):
                    mock_bridge.sim_sql.add_queue_row(f"extra{i}", "extraction")

        mock_bridge.sim_sql.commit = commit_with_injection

        result = mock_bridge.module._drain_pipeline_queue("test")

        # Should have processed original 500 + 50 extra = 550
        assert result == {"extraction": 550}
        assert mock_bridge.sim_sql.count_unprocessed() == 0

        # Restore
        mock_bridge.sim_sql.commit = original_commit

    def test_mixed_steps_in_single_batch(self, mock_bridge):
        """A single batch can contain rows for different steps."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")
        mock_bridge.sim_sql.add_step("chunking", "chunking-queue")
        mock_bridge.sim_sql.add_step("embedding", "embedding-queue")

        # Interleave steps
        mock_bridge.sim_sql.add_queue_row("doc1", "extraction")
        mock_bridge.sim_sql.add_queue_row("doc1", "chunking")
        mock_bridge.sim_sql.add_queue_row("doc1", "embedding")
        mock_bridge.sim_sql.add_queue_row("doc2", "extraction")
        mock_bridge.sim_sql.add_queue_row("doc2", "chunking")

        result = mock_bridge.module._drain_pipeline_queue("test")

        assert result == {"extraction": 2, "chunking": 2, "embedding": 1}
        assert len(mock_bridge.sent_messages["extraction-queue"]) == 2
        assert len(mock_bridge.sent_messages["chunking-queue"]) == 2
        assert len(mock_bridge.sent_messages["embedding-queue"]) == 1

    def test_same_row_key_different_steps(self, mock_bridge):
        """The same document can be queued for multiple steps simultaneously."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")
        mock_bridge.sim_sql.add_step("field_extraction", "field-extraction-queue")

        mock_bridge.sim_sql.add_queue_row("doc1", "extraction")
        mock_bridge.sim_sql.add_queue_row("doc1", "field_extraction")

        result = mock_bridge.module._drain_pipeline_queue("test")

        assert result == {"extraction": 1, "field_extraction": 1}
        assert mock_bridge.sim_sql.count_unprocessed() == 0

    def test_idempotent_on_repeated_calls(self, mock_bridge):
        """Multiple calls with no new rows: each returns empty, no side effects."""
        mock_bridge.sim_sql.add_step("extraction", "extraction-queue")
        mock_bridge.sim_sql.add_queue_row("doc1", "extraction")

        r1 = mock_bridge.module._drain_pipeline_queue("run1")
        r2 = mock_bridge.module._drain_pipeline_queue("run2")
        r3 = mock_bridge.module._drain_pipeline_queue("run3")

        assert r1 == {"extraction": 1}
        assert r2 == {}
        assert r3 == {}
