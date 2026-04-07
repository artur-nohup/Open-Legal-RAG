"""
Shared fixtures for pipeline bridge dry-run tests.

Provides an in-memory simulation of the pipeline_queue SQL table with support
for UPDLOCK/READPAST/ROWLOCK semantics, allowing realistic concurrency testing
without any Azure or SQL Server connection.

IMPORTANT: azure.functions, azure.storage.queue, and sentry_sdk may not be
installed in the local dev environment. This conftest injects lightweight stub
modules into sys.modules BEFORE function_app is imported. Modules that ARE
installed (pyodbc, azure.identity) are left untouched.
"""

import importlib
import sys
import threading
from pathlib import Path
import time
import types
from collections import OrderedDict
from dataclasses import dataclass
from typing import Optional
from unittest.mock import MagicMock, patch

import pytest


# ---------------------------------------------------------------------------
# Synthetic stub modules for missing Azure SDKs + sentry
# ---------------------------------------------------------------------------

def _install_stub_modules():
    """Install stubs for azure.functions, azure.storage.queue, and sentry_sdk
    ONLY if they cannot be imported from real packages."""

    # --- Ensure 'azure' namespace package exists (it likely does from azure-identity) ---
    try:
        import azure as _azure_pkg
    except ImportError:
        _azure_pkg = types.ModuleType("azure")
        _azure_pkg.__path__ = []
        _azure_pkg.__package__ = "azure"
        sys.modules["azure"] = _azure_pkg

    # --- azure.functions ---
    try:
        importlib.import_module("azure.functions")
    except ImportError:
        af = types.ModuleType("azure.functions")
        af.__path__ = []
        af.__package__ = "azure.functions"

        class _FunctionApp:
            def __init__(self, **kwargs):
                pass
            def function_name(self, name):
                return lambda fn: fn
            def route(self, **kwargs):
                return lambda fn: fn
            def queue_trigger(self, **kwargs):
                return lambda fn: fn
            def timer_trigger(self, **kwargs):
                return lambda fn: fn

        class _AuthLevel:
            ANONYMOUS = "anonymous"
            FUNCTION = "function"
            ADMIN = "admin"

        class _HttpResponse:
            def __init__(self, body=None, mimetype=None, status_code=200):
                self._body = body.encode("utf-8") if isinstance(body, str) else (body or b"")
                self.mimetype = mimetype
                self.status_code = status_code
            def get_body(self):
                return self._body

        class _HttpRequest:
            def __init__(self, method="POST", url="", body=b"", headers=None):
                self.method = method
                self.url = url
                self._body = body
                self.headers = headers or {}
            def get_body(self):
                return self._body

        class _QueueMessage:
            def __init__(self, body=b"", dequeue_count=1):
                self._body = body if isinstance(body, bytes) else body.encode("utf-8")
                self.dequeue_count = dequeue_count
            def get_body(self):
                return self._body

        class _TimerRequest:
            def __init__(self, past_due=False):
                self.past_due = past_due

        af.FunctionApp = _FunctionApp
        af.AuthLevel = _AuthLevel
        af.HttpRequest = _HttpRequest
        af.HttpResponse = _HttpResponse
        af.QueueMessage = _QueueMessage
        af.TimerRequest = _TimerRequest

        sys.modules["azure.functions"] = af
        # Register as attribute on the azure namespace package
        _azure_pkg = sys.modules["azure"]
        _azure_pkg.functions = af

    # --- azure.storage / azure.storage.queue ---
    try:
        importlib.import_module("azure.storage.queue")
    except ImportError:
        _azure_pkg = sys.modules["azure"]

        if "azure.storage" not in sys.modules:
            azure_storage = types.ModuleType("azure.storage")
            azure_storage.__path__ = []
            azure_storage.__package__ = "azure.storage"
            sys.modules["azure.storage"] = azure_storage
            _azure_pkg.storage = azure_storage

        asq = types.ModuleType("azure.storage.queue")
        asq.__path__ = []
        asq.__package__ = "azure.storage.queue"

        class _StubQueueClient:
            def __init__(self, *a, **kw):
                pass
            @classmethod
            def from_connection_string(cls, *a, **kw):
                return cls()
            def send_message(self, msg):
                pass

        asq.QueueClient = _StubQueueClient
        sys.modules["azure.storage.queue"] = asq
        sys.modules["azure.storage"].queue = asq

    # --- sentry_sdk ---
    try:
        importlib.import_module("sentry_sdk")
    except ImportError:
        sentry = types.ModuleType("sentry_sdk")
        sentry.__path__ = []
        sentry.__package__ = "sentry_sdk"
        sentry.init = lambda **kw: None
        sentry.set_tag = lambda *a, **kw: None
        sentry.capture_exception = lambda *a, **kw: None
        sentry.flush = lambda *a, **kw: None

        metrics = types.ModuleType("sentry_sdk.metrics")
        metrics.__package__ = "sentry_sdk.metrics"
        metrics.count = lambda *a, **kw: None
        metrics.distribution = lambda *a, **kw: None
        metrics.gauge = lambda *a, **kw: None
        sentry.metrics = metrics

        sys.modules["sentry_sdk"] = sentry
        sys.modules["sentry_sdk.metrics"] = metrics


# Install stubs at conftest load time (before collection)
_install_stub_modules()


# ---------------------------------------------------------------------------
# In-memory SQL simulation
# ---------------------------------------------------------------------------

@dataclass
class PipelineQueueRow:
    id: int
    row_key: str
    step_id: str
    queued_at: float
    processed_at: Optional[float] = None
    locked_by: Optional[int] = None


@dataclass
class PipelineStepRow:
    step_id: str
    queue_name: str
    is_active: bool = True


class SimulatedSQL:
    """Thread-safe in-memory simulation of the SQL tables used by the bridge.

    Simulates pipeline_queue with UPDLOCK/READPAST/ROWLOCK semantics and
    pipeline_steps as a simple lookup table.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._next_id = 1
        self.queue_rows: OrderedDict[int, PipelineQueueRow] = OrderedDict()
        self.step_rows: dict[str, PipelineStepRow] = {}
        self._connection_locks: dict[int, set[int]] = {}

    def add_queue_row(self, row_key: str, step_id: str, queued_at: Optional[float] = None):
        with self._lock:
            row_id = self._next_id
            self._next_id += 1
            self.queue_rows[row_id] = PipelineQueueRow(
                id=row_id, row_key=row_key, step_id=step_id,
                queued_at=queued_at or time.time(),
            )
            return row_id

    def add_step(self, step_id: str, queue_name: str, is_active: bool = True):
        self.step_rows[step_id] = PipelineStepRow(
            step_id=step_id, queue_name=queue_name, is_active=is_active,
        )

    def select_batch(self, conn_id: int, batch_size: int, use_locks: bool = True):
        with self._lock:
            result = []
            for row in self.queue_rows.values():
                if len(result) >= batch_size:
                    break
                if row.processed_at is not None:
                    continue
                if use_locks and row.locked_by is not None and row.locked_by != conn_id:
                    continue
                result.append(row)

            if use_locks:
                if conn_id not in self._connection_locks:
                    self._connection_locks[conn_id] = set()
                for row in result:
                    row.locked_by = conn_id
                    self._connection_locks[conn_id].add(row.id)

            return [(r.id, r.row_key, r.step_id) for r in result]

    def select_active_steps(self):
        return [
            (s.step_id, s.queue_name)
            for s in self.step_rows.values()
            if s.is_active
        ]

    def update_processed(self, conn_id: int, row_ids: list[int]):
        with self._lock:
            now = time.time()
            for row_id in row_ids:
                if row_id in self.queue_rows:
                    self.queue_rows[row_id].processed_at = now

    def commit(self, conn_id: int):
        with self._lock:
            locked_ids = self._connection_locks.pop(conn_id, set())
            for row_id in locked_ids:
                if row_id in self.queue_rows:
                    self.queue_rows[row_id].locked_by = None

    def count_unprocessed(self) -> int:
        with self._lock:
            return sum(1 for r in self.queue_rows.values() if r.processed_at is None)

    def count_processed(self) -> int:
        with self._lock:
            return sum(1 for r in self.queue_rows.values() if r.processed_at is not None)


# ---------------------------------------------------------------------------
# Mock cursor and connection
# ---------------------------------------------------------------------------

class MockCursor:
    def __init__(self, sql: SimulatedSQL, conn_id: int):
        self._sql = sql
        self._conn_id = conn_id
        self._results: list = []
        self.rowcount = 0

    def execute(self, query: str, *params):
        q = query.upper().strip()

        if "FROM PIPELINE_STEPS" in q:
            self._results = self._sql.select_active_steps()
            self.rowcount = len(self._results)

        elif "FROM PIPELINE_QUEUE" in q and "SELECT" in q:
            use_locks = "UPDLOCK" in q
            batch_size = 500
            if params:
                batch_size = int(params[0])
            self._results = self._sql.select_batch(self._conn_id, batch_size, use_locks)
            self.rowcount = len(self._results)

        elif "UPDATE PIPELINE_QUEUE" in q and "PROCESSED_AT" in q:
            row_ids = [int(p) for p in params]
            self._sql.update_processed(self._conn_id, row_ids)
            self.rowcount = len(row_ids)

        elif "INSERT INTO PIPELINE_QUEUE" in q:
            self.rowcount = 0
        elif "DELETE FROM PIPELINE_QUEUE" in q:
            self.rowcount = 0
        elif "UPDATE DSS" in q:
            self.rowcount = 0
        else:
            self._results = []
            self.rowcount = 0

    def fetchall(self):
        return list(self._results)

    def close(self):
        pass


class MockConnection:
    _id_counter = 0
    _id_lock = threading.Lock()

    def __init__(self, sql: SimulatedSQL):
        with MockConnection._id_lock:
            MockConnection._id_counter += 1
            self._conn_id = MockConnection._id_counter
        self._sql = sql
        self.autocommit = True

    def cursor(self):
        return MockCursor(self._sql, self._conn_id)

    def commit(self):
        self._sql.commit(self._conn_id)

    def close(self):
        self._sql.commit(self._conn_id)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


# ---------------------------------------------------------------------------
# Mock QueueClient factory
# ---------------------------------------------------------------------------

def _make_mock_queue_client(queue_name, sent_messages, send_failure_queues, send_failure_row_keys):
    import base64
    import json

    client = MagicMock()
    client.queue_name = queue_name

    def send_message_side_effect(message):
        if queue_name in send_failure_queues:
            raise Exception(f"Simulated send failure for queue {queue_name}")
        try:
            decoded = json.loads(base64.b64decode(message))
            key = (decoded.get("row_key"), decoded.get("step_id"))
            if key in send_failure_row_keys:
                raise Exception(f"Simulated send failure for {key}")
        except (json.JSONDecodeError, KeyError):
            pass
        if queue_name not in sent_messages:
            sent_messages[queue_name] = []
        sent_messages[queue_name].append(message)

    client.send_message.side_effect = send_message_side_effect
    return client


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def sim_sql():
    MockConnection._id_counter = 0
    return SimulatedSQL()


@pytest.fixture
def env_vars():
    return {
        "SqlConnectionString": (
            "Server=testserver.database.windows.net;"
            "Initial Catalog=testdb;"
            "User ID=testuser;"
            "Password=testpass;"
        ),
        "QUEUE_ACCOUNT_NAME": "stpipelinetest",
        "QueueStorageConnection": (
            "DefaultEndpointsProtocol=https;"
            "AccountName=stfunctest;"
            "AccountKey=dGVzdA==;"
            "EndpointSuffix=core.windows.net"
        ),
        "BRIDGE_SIGNAL_QUEUE": "bridge-signal",
    }


@pytest.fixture
def mock_env(env_vars):
    with patch.dict("os.environ", env_vars, clear=False):
        yield env_vars


@pytest.fixture
def sent_messages():
    return {}


@pytest.fixture
def signal_messages():
    return []


@pytest.fixture
def send_failure_queues():
    return set()


@pytest.fixture
def send_failure_row_keys():
    return set()


@pytest.fixture
def mock_bridge(sim_sql, mock_env, sent_messages, signal_messages,
                send_failure_queues, send_failure_row_keys):
    """Comprehensive mock: patches pyodbc.connect, monkey-patches helper
    functions, and yields a namespace with all test handles.

    We avoid unittest.mock.patch for azure.* because some sub-packages are
    real (azure.identity) and some are our stubs (azure.functions). Instead:
      1. Replace pyodbc.connect directly on the pyodbc module.
      2. Replace DefaultAzureCredential directly on azure.identity.
      3. Import function_app (picks up stubs + patched modules).
      4. Monkey-patch _get_queue_client and _get_signal_queue_client.
    """
    import pyodbc as _real_pyodbc
    import azure.identity as _ai

    # --- Save originals ---
    _orig_pyodbc_connect = _real_pyodbc.connect
    _orig_dac = _ai.DefaultAzureCredential

    # --- Replace pyodbc.connect ---
    def _mock_connect(conn_str, **kwargs):
        return MockConnection(sim_sql)

    _real_pyodbc.connect = _mock_connect

    # --- Replace DefaultAzureCredential ---
    _ai.DefaultAzureCredential = lambda **kw: MagicMock()

    # --- Fresh import of function_app ---
    bridge_path = str(Path(__file__).resolve().parent.parent)
    path_added = bridge_path not in sys.path
    if path_added:
        sys.path.insert(0, bridge_path)

    for key in list(sys.modules.keys()):
        if key == "function_app" or key.startswith("function_app."):
            del sys.modules[key]

    import function_app as module

    # --- Restore DefaultAzureCredential (only needed during import) ---
    _ai.DefaultAzureCredential = _orig_dac

    # --- Build mock queue clients ---
    queue_clients: dict[str, MagicMock] = {}

    def _mock_get_queue_client(queue_name):
        if queue_name not in queue_clients:
            queue_clients[queue_name] = _make_mock_queue_client(
                queue_name, sent_messages, send_failure_queues, send_failure_row_keys,
            )
        return queue_clients[queue_name]

    mock_signal_client = MagicMock()
    mock_signal_client.send_message.side_effect = lambda msg: signal_messages.append(msg)

    # --- Monkey-patch module-level helpers ---
    _orig_get_qc = module._get_queue_client
    _orig_get_sig = module._get_signal_queue_client

    module._queue_clients = {}
    module._get_queue_client = _mock_get_queue_client
    module._get_signal_queue_client = lambda: mock_signal_client

    # --- Yield namespace ---
    class _NS:
        pass

    ns = _NS()
    ns.sim_sql = sim_sql
    ns.sent_messages = sent_messages
    ns.signal_messages = signal_messages
    ns.module = module
    ns.queue_clients = queue_clients
    ns.signal_client = mock_signal_client
    ns.send_failure_queues = send_failure_queues
    ns.send_failure_row_keys = send_failure_row_keys

    yield ns

    # --- Teardown ---
    module._get_queue_client = _orig_get_qc
    module._get_signal_queue_client = _orig_get_sig
    module._queue_clients = {}

    _real_pyodbc.connect = _orig_pyodbc_connect

    if path_added and bridge_path in sys.path:
        sys.path.remove(bridge_path)
    for key in list(sys.modules.keys()):
        if key == "function_app" or key.startswith("function_app."):
            del sys.modules[key]
