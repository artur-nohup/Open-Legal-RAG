import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from session_manager import SessionManager

logger = logging.getLogger("ws-orchestrator.ws")
router = APIRouter()


@router.websocket("/ws/worker/{session_id}")
async def worker_websocket(ws: WebSocket, session_id: str):
    manager: SessionManager = ws.app.state.manager

    await ws.accept()

    session = manager.register_worker(session_id, ws)
    if session is None:
        await ws.close(code=4004, reason=f"Unknown session: {session_id}")
        return

    logger.info("Worker WebSocket connected for session %s", session_id)

    try:
        while True:
            data = await ws.receive_json()

            if data.get("type") == "response" and session.pending_command:
                if not session.pending_command.done():
                    session.pending_command.set_result(
                        {
                            "stdout": data.get("stdout", ""),
                            "stderr": data.get("stderr", ""),
                            "exit_code": data.get("exit_code", -1),
                            "duration_ms": data.get("duration_ms", 0),
                        }
                    )
            elif data.get("type") == "shutdown_complete":
                logger.info(
                    "Worker completed shutdown for session %s", session_id
                )
                break
            elif data.get("type") == "heartbeat":
                pass
            else:
                logger.warning(
                    "Unknown message type from worker %s: %s",
                    session_id,
                    data.get("type"),
                )

    except WebSocketDisconnect:
        logger.info("Worker WebSocket disconnected for session %s", session_id)
    except Exception:
        logger.exception("WebSocket error for session %s", session_id)
    finally:
        manager.unregister_worker(session_id)
