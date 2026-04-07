"""Workspace Dashboard -- local web UI for managing the workspace system.

Run: python -m dashboard
Or:  cd applications/workspace/dashboard && uvicorn main:app --reload
"""

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from api_client import OrchestratorClient

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("ws-dashboard")

ORCHESTRATOR_URL = os.environ.get("WS_SERVER", "http://localhost:8000")
ADMIN_TOKEN = os.environ.get("WS_TOKEN", "")


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.client = OrchestratorClient(ORCHESTRATOR_URL, ADMIN_TOKEN)
    yield
    await app.state.client.close()


app = FastAPI(title="Workspace Dashboard", lifespan=lifespan)

templates_dir = os.path.join(os.path.dirname(__file__), "templates")
static_dir = os.path.join(os.path.dirname(__file__), "static")

templates = Jinja2Templates(directory=templates_dir)
app.mount("/static", StaticFiles(directory=static_dir), name="static")


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    """Dashboard home -- overview of sessions and tasks."""
    client: OrchestratorClient = request.app.state.client
    try:
        sessions = await client.list_sessions()
        tasks = await client.list_tasks()
        health = await client.health()
    except Exception as e:
        return templates.TemplateResponse("error.html", {
            "request": request, "error": str(e),
            "hint": f"Is the orchestrator running at {ORCHESTRATOR_URL}?"
        })

    return templates.TemplateResponse("index.html", {
        "request": request,
        "sessions": sessions,
        "tasks": tasks,
        "health": health,
        "server_url": ORCHESTRATOR_URL,
    })


@app.get("/tasks", response_class=HTMLResponse)
async def tasks_page(request: Request):
    client: OrchestratorClient = request.app.state.client
    tasks = await client.list_tasks()
    return templates.TemplateResponse("tasks.html", {"request": request, "tasks": tasks})


@app.get("/sessions", response_class=HTMLResponse)
async def sessions_page(request: Request):
    client: OrchestratorClient = request.app.state.client
    sessions = await client.list_sessions()
    return templates.TemplateResponse("sessions.html", {"request": request, "sessions": sessions})


@app.get("/tokens", response_class=HTMLResponse)
async def tokens_page(request: Request):
    client: OrchestratorClient = request.app.state.client
    try:
        tokens = await client.list_tokens()
    except Exception:
        tokens = []
    return templates.TemplateResponse("tokens.html", {"request": request, "tokens": tokens})


@app.post("/tokens/create")
async def create_token(request: Request):
    form = await request.form()
    client: OrchestratorClient = request.app.state.client

    # Parse task_ids: comma-separated string to list, or None for unrestricted
    raw_task_ids = (form.get("task_ids") or "").strip()
    task_ids = [t.strip() for t in raw_task_ids.split(",") if t.strip()] or None

    result = await client.create_token(
        task_ids=task_ids,
        activation_window_hours=int(form.get("activation_window_hours", 168)),
        usage_lifetime_hours=int(form.get("usage_lifetime_hours", 24)),
        count=int(form.get("count", 1)),
    )
    # result is {"tokens": [...]}, pass the list to the template
    return templates.TemplateResponse("token_created.html", {
        "request": request, "tokens": result.get("tokens", []),
    })


@app.post("/tokens/revoke")
async def revoke_token(request: Request):
    form = await request.form()
    token_string = form["token_string"]
    client: OrchestratorClient = request.app.state.client
    await client.revoke_token(token_string)
    return RedirectResponse(url="/tokens", status_code=303)


@app.get("/tasks/new", response_class=HTMLResponse)
async def task_create_page(request: Request):
    return templates.TemplateResponse("task_create.html", {"request": request})


@app.post("/tasks/create")
async def create_task(request: Request):
    form = await request.form()
    client: OrchestratorClient = request.app.state.client
    task_id = form["task_id"].strip()
    description = (form.get("description") or "").strip()
    guide = (form.get("guide") or "").strip()
    raw_keywords = (form.get("keywords") or "").strip()
    keywords = [k.strip() for k in raw_keywords.split(",") if k.strip()] or None
    await client.create_task(
        task_id=task_id,
        description=description,
        guide=guide,
        keywords=keywords,
    )
    return RedirectResponse(url="/tasks", status_code=303)


@app.get("/tasks/{task_id}/content", response_class=HTMLResponse)
async def task_content_page(task_id: str, request: Request):
    client: OrchestratorClient = request.app.state.client
    try:
        skills = await client.list_skills(task_id)
    except Exception:
        skills = []
    try:
        memories = await client.list_memories(task_id)
    except Exception:
        memories = []
    return templates.TemplateResponse("task_content.html", {
        "request": request, "task_id": task_id,
        "skills": skills, "memories": memories,
    })


@app.post("/tasks/{task_id}/validate")
async def validate_task(task_id: str, request: Request):
    client: OrchestratorClient = request.app.state.client
    result = await client.validate_task(task_id)
    return templates.TemplateResponse("validation_result.html", {
        "request": request, "task_id": task_id, "result": result,
    })


@app.get("/merge/{task_id}", response_class=HTMLResponse)
async def merge_page(task_id: str, request: Request):
    client: OrchestratorClient = request.app.state.client
    try:
        branches = await client.list_branches(task_id)
    except Exception:
        branches = {"branches": []}
    return templates.TemplateResponse("merge.html", {
        "request": request, "task_id": task_id, "branches": branches,
    })


@app.post("/merge/{task_id}")
async def trigger_merge(task_id: str, request: Request):
    client: OrchestratorClient = request.app.state.client
    result = await client.merge_all(task_id)
    return templates.TemplateResponse("merge_result.html", {
        "request": request, "task_id": task_id, "result": result,
    })


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8080)
