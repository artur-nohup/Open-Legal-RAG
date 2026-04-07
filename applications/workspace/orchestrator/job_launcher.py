import asyncio
import logging
import os

from azure.identity import DefaultAzureCredential
from azure.mgmt.appcontainers import ContainerAppsAPIClient

logger = logging.getLogger("ws-orchestrator.launcher")


class JobLauncher:
    def __init__(self):
        self.credential = DefaultAzureCredential()
        self.subscription_id = os.environ.get(
            "AZURE_SUBSCRIPTION_ID", "REDACTED"
        )
        self.resource_group = os.environ["RESOURCE_GROUP"]
        self.job_name = os.environ.get("JOB_NAME", "ws-worker")
        self.client = ContainerAppsAPIClient(
            self.credential, self.subscription_id
        )
        self._base_container = None

    def _load_base_container(self):
        """Fetch image and env vars from the Job definition (cached)."""
        if self._base_container is None:
            job = self.client.jobs.get(self.resource_group, self.job_name)
            container = job.template.containers[0]
            self._base_container = {
                "image": container.image,
                "env": [
                    {"name": e.name, "value": e.value}
                    for e in (container.env or [])
                    if e.value is not None
                ],
            }
            logger.info(
                "Resolved worker image: %s, base env vars: %s",
                self._base_container["image"],
                [e["name"] for e in self._base_container["env"]],
            )
        return self._base_container

    def _build_template(self, extra_env: list[dict]) -> dict:
        """Build execution template merging base env with overrides."""
        base = self._load_base_container()
        # Start with base env, let overrides win
        override_names = {e["name"] for e in extra_env}
        merged_env = [
            e for e in base["env"] if e["name"] not in override_names
        ] + extra_env

        return {
            "containers": [
                {
                    "name": "ws-worker",
                    "image": base["image"],
                    "env": merged_env,
                }
            ],
        }

    async def start_job(self, session_id: str, task_id: str):
        """Start a CA Job execution with session/task overrides."""
        template = await asyncio.to_thread(
            self._build_template,
            [
                {"name": "SESSION_ID", "value": session_id},
                {"name": "TASK_ID", "value": task_id},
            ],
        )

        try:
            await asyncio.to_thread(
                self.client.jobs.begin_start,
                self.resource_group,
                self.job_name,
                template,
            )
            logger.info(
                "Started CA Job for session %s, task %s", session_id, task_id
            )
        except Exception:
            logger.exception(
                "Failed to start CA Job for session %s", session_id
            )
            raise

    async def start_index_job(self, task_id: str):
        """Start a CA Job execution in index mode for a task."""
        session_id = f"index-{task_id}"
        template = await asyncio.to_thread(
            self._build_template,
            [
                {"name": "MODE", "value": "index"},
                {"name": "SESSION_ID", "value": session_id},
                {"name": "TASK_ID", "value": task_id},
            ],
        )

        try:
            await asyncio.to_thread(
                self.client.jobs.begin_start,
                self.resource_group,
                self.job_name,
                template,
            )
            logger.info(
                "Started index CA Job for task %s (session=%s)",
                task_id,
                session_id,
            )
        except Exception:
            logger.exception(
                "Failed to start index CA Job for task %s", task_id
            )
            raise

    async def stop_job(self, session_id: str):
        """Stop a CA Job execution (best effort)."""
        logger.info(
            "Stop requested for session %s (job will self-terminate)",
            session_id,
        )
