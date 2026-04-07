import asyncio
import logging
import os
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum

import sentry_sdk

logger = logging.getLogger("ws-orchestrator.session")

IDLE_TIMEOUT_SECONDS = int(os.environ.get("WS_IDLE_TIMEOUT", "1800"))  # 30 min default
MAX_SESSION_DURATION = int(os.environ.get("WS_MAX_DURATION", "7200"))  # 2 hour default
MAX_CONCURRENT_SESSIONS = int(os.environ.get("WS_MAX_CONCURRENT", "10"))


class SessionStatus(str, Enum):
    STARTING = "starting"
    READY = "ready"
    BUSY = "busy"
    CLOSING = "closing"
    CLOSED = "closed"
    FAILED = "failed"
    TIMED_OUT = "timed_out"


@dataclass
class Session:
    id: str
    task_id: str
    status: SessionStatus
    created_at: datetime
    ws_connection: object = None
    pending_command: asyncio.Future | None = None
    last_activity: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class SessionManager:
    def __init__(self):
        self.sessions: dict[str, Session] = {}
        self._watchdog_task: asyncio.Task | None = None

    async def create_session(self, task_id: str, job_launcher) -> Session:
        # Check concurrent session limit
        active = [
            s
            for s in self.sessions.values()
            if s.status
            not in (SessionStatus.CLOSED, SessionStatus.FAILED, SessionStatus.TIMED_OUT)
        ]
        if len(active) >= MAX_CONCURRENT_SESSIONS:
            raise ValueError(
                f"Maximum concurrent sessions ({MAX_CONCURRENT_SESSIONS}) reached"
            )

        session_id = str(uuid.uuid4())[:8]
        session = Session(
            id=session_id,
            task_id=task_id,
            status=SessionStatus.STARTING,
            created_at=datetime.now(timezone.utc),
        )
        self.sessions[session_id] = session

        # Start CA Job
        await job_launcher.start_job(session_id, task_id)

        # Start watchdog if not already running
        if self._watchdog_task is None or self._watchdog_task.done():
            self._watchdog_task = asyncio.create_task(self._watchdog_loop())

        logger.info("Session %s created for task %s", session_id, task_id)
        sentry_sdk.metrics.count("ws.session.created", 1, attributes={"task_id": task_id})
        sentry_sdk.metrics.gauge(
            "ws.sessions.active", len(active) + 1, attributes={}
        )
        return session

    def register_worker(self, session_id: str, ws) -> Session | None:
        session = self.sessions.get(session_id)
        if session is None:
            return None
        session.ws_connection = ws
        session.status = SessionStatus.READY
        session.last_activity = datetime.now(timezone.utc)
        logger.info("Worker connected for session %s", session_id)
        return session

    def unregister_worker(self, session_id: str):
        session = self.sessions.get(session_id)
        if session:
            session.ws_connection = None
            if session.status not in (
                SessionStatus.CLOSING,
                SessionStatus.CLOSED,
                SessionStatus.FAILED,
            ):
                session.status = SessionStatus.FAILED
                sentry_sdk.metrics.count("ws.worker.disconnected_unexpectedly", 1)
                logger.warning(
                    "Worker disconnected unexpectedly for session %s", session_id
                )

    async def execute_command(
        self, session_id: str, command: str, timeout: int = 120
    ) -> dict:
        session = self.sessions.get(session_id)
        if session is None:
            raise ValueError(f"Session {session_id} not found")
        if session.status == SessionStatus.STARTING:
            raise ValueError(
                f"Session {session_id} is still starting (worker not connected yet)"
            )
        if session.status not in (SessionStatus.READY,):
            raise ValueError(
                f"Session {session_id} is in state {session.status}, cannot execute"
            )
        if session.ws_connection is None:
            raise ValueError(f"Session {session_id} has no worker connection")

        request_id = str(uuid.uuid4())[:8]

        session.status = SessionStatus.BUSY
        session.last_activity = datetime.now(timezone.utc)
        sentry_sdk.set_context("ws_session", {
            "session_id": session_id,
            "task_id": session.task_id,
            "command": command[:200],
        })

        # Create future for response
        loop = asyncio.get_event_loop()
        session.pending_command = loop.create_future()

        # Send command to worker
        await session.ws_connection.send_json(
            {
                "type": "command",
                "command": command,
                "timeout": timeout,
                "request_id": request_id,
            }
        )

        try:
            result = await asyncio.wait_for(
                session.pending_command, timeout=timeout + 10
            )
            sentry_sdk.metrics.count(
                "ws.command.relayed", 1,
                attributes={"task_id": session.task_id, "session_id": session_id},
            )
            return result
        except asyncio.TimeoutError:
            sentry_sdk.metrics.count(
                "ws.command.relayed", 1,
                attributes={"task_id": session.task_id, "session_id": session_id},
            )
            return {
                "stdout": "",
                "stderr": "Command timed out",
                "exit_code": -1,
                "duration_ms": timeout * 1000,
            }
        finally:
            session.status = SessionStatus.READY
            session.pending_command = None
            session.last_activity = datetime.now(timezone.utc)

    async def close_session(self, session_id: str):
        session = self.sessions.get(session_id)
        if session is None:
            raise ValueError(f"Session {session_id} not found")

        if session.ws_connection and session.status in (
            SessionStatus.READY,
            SessionStatus.BUSY,
        ):
            session.status = SessionStatus.CLOSING
            await session.ws_connection.send_json({"type": "shutdown"})
            # Give worker time to commit and push
            try:
                await asyncio.wait_for(self._wait_for_close(session), timeout=60)
            except asyncio.TimeoutError:
                logger.warning("Session %s shutdown timed out", session_id)

        session.status = SessionStatus.CLOSED
        duration_s = (datetime.now(timezone.utc) - session.created_at).total_seconds()
        logger.info("Session %s closed", session_id)
        sentry_sdk.metrics.count(
            "ws.session.closed", 1,
            attributes={"task_id": session.task_id},
        )
        sentry_sdk.metrics.distribution(
            "ws.session.duration", duration_s, unit="second",
            attributes={"task_id": session.task_id},
        )
        active = [
            s for s in self.sessions.values()
            if s.status not in (
                SessionStatus.CLOSED, SessionStatus.FAILED, SessionStatus.TIMED_OUT
            )
        ]
        sentry_sdk.metrics.gauge("ws.sessions.active", len(active), attributes={})

        # Trigger auto-merge for the task's session branch
        try:
            from merge import merge_branch
            branch = f"session/{session_id}"
            result = await asyncio.to_thread(merge_branch, session.task_id, branch)
            logger.info("Auto-merge for session %s: %s (%s)",
                        session_id, result.strategy, result.message[:100])
        except Exception as e:
            logger.warning("Auto-merge failed for session %s: %s", session_id, e)
            sentry_sdk.capture_exception(e)

    async def _wait_for_close(self, session: Session):
        while session.ws_connection is not None:
            await asyncio.sleep(0.5)

    def get_session(self, session_id: str) -> Session | None:
        return self.sessions.get(session_id)

    def list_sessions(self) -> list[Session]:
        return [
            s
            for s in self.sessions.values()
            if s.status not in (SessionStatus.CLOSED, SessionStatus.FAILED)
        ]

    async def _watchdog_loop(self):
        """Periodically check for idle and expired sessions."""
        while True:
            try:
                await asyncio.sleep(60)
                now = datetime.now(timezone.utc)
                for session in list(self.sessions.values()):
                    if session.status in (
                        SessionStatus.CLOSED,
                        SessionStatus.FAILED,
                        SessionStatus.TIMED_OUT,
                    ):
                        continue

                    idle_seconds = (now - session.last_activity).total_seconds()
                    age_seconds = (now - session.created_at).total_seconds()

                    if idle_seconds > IDLE_TIMEOUT_SECONDS:
                        logger.warning(
                            "Session %s idle for %ds (limit %ds) — closing",
                            session.id,
                            int(idle_seconds),
                            IDLE_TIMEOUT_SECONDS,
                        )
                        try:
                            await self.close_session(session.id)
                        except Exception:
                            pass
                        sentry_sdk.metrics.count("ws.session.timed_out", 1, attributes={"reason": "idle"})
                        session.status = SessionStatus.TIMED_OUT
                    elif age_seconds > MAX_SESSION_DURATION:
                        logger.warning(
                            "Session %s exceeded max duration %ds — closing",
                            session.id,
                            MAX_SESSION_DURATION,
                        )
                        try:
                            await self.close_session(session.id)
                        except Exception:
                            pass
                        sentry_sdk.metrics.count("ws.session.timed_out", 1, attributes={"reason": "max_duration"})
                        session.status = SessionStatus.TIMED_OUT
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error("Watchdog error: %s", e)

    async def shutdown(self):
        if self._watchdog_task and not self._watchdog_task.done():
            self._watchdog_task.cancel()
            try:
                await self._watchdog_task
            except asyncio.CancelledError:
                pass

        for session_id in list(self.sessions.keys()):
            session = self.sessions[session_id]
            if session.status not in (SessionStatus.CLOSED, SessionStatus.FAILED):
                try:
                    await self.close_session(session_id)
                except Exception as e:
                    logger.warning(
                        "Error closing session %s during shutdown: %s", session_id, e
                    )
