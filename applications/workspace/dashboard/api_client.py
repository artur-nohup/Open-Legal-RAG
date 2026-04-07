"""HTTP client for the orchestrator API."""

import httpx


class OrchestratorClient:
    def __init__(self, base_url: str, token: str):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.client = httpx.AsyncClient(
            base_url=self.base_url,
            headers={"Authorization": f"Bearer {token}"},
            timeout=30.0,
        )

    async def close(self):
        await self.client.aclose()

    async def health(self) -> dict:
        r = await self.client.get("/health")
        r.raise_for_status()
        return r.json()

    async def list_sessions(self) -> list[dict]:
        r = await self.client.get("/sessions")
        r.raise_for_status()
        return r.json()

    async def list_tasks(self, search: str = "") -> list[dict]:
        params = {"search": search} if search else {}
        r = await self.client.get("/tasks", params=params)
        r.raise_for_status()
        return r.json()

    async def list_tokens(self) -> list[dict]:
        r = await self.client.get("/tokens")
        r.raise_for_status()
        return r.json()

    async def create_token(
        self,
        task_ids: list[str] | None = None,
        activation_window_hours: int = 168,
        usage_lifetime_hours: int = 24,
        count: int = 1,
    ) -> dict:
        body: dict = {
            "activation_window_hours": activation_window_hours,
            "usage_lifetime_hours": usage_lifetime_hours,
            "count": count,
        }
        if task_ids:
            body["task_ids"] = task_ids
        r = await self.client.post("/tokens", json=body)
        r.raise_for_status()
        return r.json()

    async def revoke_token(self, token_string: str):
        r = await self.client.delete(f"/tokens/{token_string}")
        r.raise_for_status()

    async def list_branches(self, task_id: str) -> dict:
        r = await self.client.get(f"/merge/{task_id}/branches")
        r.raise_for_status()
        return r.json()

    async def merge_all(self, task_id: str) -> dict:
        r = await self.client.post(f"/merge/{task_id}")
        r.raise_for_status()
        return r.json()

    async def list_skills(self, task_id: str) -> list[dict]:
        r = await self.client.get(f"/tasks/{task_id}/skills")
        r.raise_for_status()
        return r.json()

    async def list_memories(self, task_id: str) -> list[dict]:
        r = await self.client.get(f"/tasks/{task_id}/memories")
        r.raise_for_status()
        return r.json()

    async def validate_task(self, task_id: str) -> dict:
        r = await self.client.post(f"/tasks/{task_id}/validate")
        r.raise_for_status()
        return r.json()

    async def create_task(
        self,
        task_id: str,
        description: str = "",
        guide: str = "",
        keywords: list[str] | None = None,
    ) -> dict:
        body: dict = {"task_id": task_id}
        if description:
            body["description"] = description
        if guide:
            body["guide"] = guide
        if keywords:
            body["keywords"] = keywords
        r = await self.client.post("/tasks", json=body)
        r.raise_for_status()
        return r.json()

    async def get_task_guide(self, task_id: str) -> dict:
        r = await self.client.get(f"/tasks/{task_id}/guide")
        r.raise_for_status()
        return r.json()
