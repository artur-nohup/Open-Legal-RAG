"""Minimal TCP health probe for queue workers without HTTP servers.

Opens a TCP listener on a configurable port after the worker has
finished initialization.  Container Apps startup probes check this
port to determine if the worker started successfully.

If the worker crashes on import or during init, the port never opens
and the startup probe fails — causing the revision to be marked Failed
rather than burning resources in an endless crash loop.
"""

import logging
import os
import socket
import threading

logger = logging.getLogger(__name__)

_HEALTH_PORT_DEFAULT = 8081


def start_health_probe(port: int | None = None) -> None:
    """Start a TCP listener on the given port in a daemon thread.

    Call this AFTER successful initialization to signal readiness.
    """
    port = port or int(os.environ.get("HEALTH_PORT", str(_HEALTH_PORT_DEFAULT)))

    def _serve() -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("0.0.0.0", port))
            s.listen(1)
            logger.info("Health probe listening on port %d", port)
            while True:
                conn, _ = s.accept()
                conn.close()

    t = threading.Thread(target=_serve, daemon=True)
    t.start()
