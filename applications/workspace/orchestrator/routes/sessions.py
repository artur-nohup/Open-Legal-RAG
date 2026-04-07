import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from routes.auth import verify_token
from session_manager import SessionManager

logger = logging.getLogger("ws-orchestrator.routes.sessions")
router = APIRouter(
    prefix="/sessions",
    tags=["sessions"],
    dependencies=[Depends(verify_token)],
)


class CreateSessionRequest(BaseModel):
    task_id: str


class ExecRequest(BaseModel):
    command: str
    timeout: int = 120


class ExecResponse(BaseModel):
    stdout: str
    stderr: str
    exit_code: int
    duration_ms: int


class SessionResponse(BaseModel):
    session_id: str
    task_id: str
    status: str
    created_at: str


def _get_manager(request: Request) -> SessionManager:
    return request.app.state.manager


@router.post("", status_code=201, response_model=SessionResponse)
async def create_session(body: CreateSessionRequest, request: Request):
    # Task scope check for pre-minted tokens.
    # Admin and Entra ID tokens bypass this — they have full access.
    auth_type = getattr(request.state, "auth_type", None)
    if auth_type == "bearer_token":
        token_task_ids = getattr(request.state, "token_task_ids", None)
        if token_task_ids is not None:
            # Token is scoped — check if requested task_id is allowed
            if body.task_id not in token_task_ids:
                raise HTTPException(
                    status_code=403,
                    detail=(
                        f"Token is not authorized for task '{body.task_id}'. "
                        f"Allowed tasks: {token_task_ids}"
                    ),
                )

    manager = _get_manager(request)
    launcher = request.app.state.launcher
    session = await manager.create_session(body.task_id, launcher)
    return SessionResponse(
        session_id=session.id,
        task_id=session.task_id,
        status=session.status.value,
        created_at=session.created_at.isoformat(),
    )


@router.get("", response_model=list[SessionResponse])
async def list_sessions(request: Request):
    manager = _get_manager(request)
    return [
        SessionResponse(
            session_id=s.id,
            task_id=s.task_id,
            status=s.status.value,
            created_at=s.created_at.isoformat(),
        )
        for s in manager.list_sessions()
    ]


@router.get("/{session_id}", response_model=SessionResponse)
async def get_session(session_id: str, request: Request):
    manager = _get_manager(request)
    session = manager.get_session(session_id)
    if session is None:
        raise HTTPException(
            status_code=404, detail=f"Session {session_id} not found"
        )
    return SessionResponse(
        session_id=session.id,
        task_id=session.task_id,
        status=session.status.value,
        created_at=session.created_at.isoformat(),
    )


@router.post("/{session_id}/exec", response_model=ExecResponse)
async def exec_command(session_id: str, body: ExecRequest, request: Request):
    manager = _get_manager(request)
    try:
        result = await manager.execute_command(
            session_id, body.command, body.timeout
        )
        return ExecResponse(**result)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/{session_id}", status_code=204)
async def delete_session(session_id: str, request: Request):
    manager = _get_manager(request)
    try:
        await manager.close_session(session_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
