"""Tests for the manual processing API (/api/process and /api/jobs).

All tests run without an LLM by providing a template directly or using
fixed chunking mode.
"""

from __future__ import annotations

import sys
import time

import pytest
from fastapi.testclient import TestClient

from agentic_chunker.api.app import app
from agentic_chunker.core.models import ChunkingTemplate
from agentic_chunker.llm.client import GenerationResult
from agentic_chunker.storage.settings import Settings

# Get the actual module object (not the FastAPI instance re-exported by __init__)
_app_module = sys.modules["agentic_chunker.api.app"]

SAMPLE_DOCUMENT = """\
CONFIDENTIALITY AGREEMENT

This Agreement is entered into as of January 1, 2024.

1. Definitions
For purposes of this Agreement, "Confidential Information" means
any non-public information disclosed by either party.

2. Obligations
The Receiving Party shall hold and maintain the Confidential
Information in strict confidence.

3. Term
This Agreement shall remain in effect for a period of two (2) years
from the date of execution.

4. Governing Law
This Agreement shall be governed by and construed in accordance
with the laws of the State of Delaware.
"""

# A simple template that splits by numbered clauses
TEMPLATE = {
    "chunks": [
        {
            "method": "regex_split",
            "pattern": r"^\d+\.\s",
        }
    ]
}

TEST_API_KEY = "test-process-key-12345"


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("PROCESS_API_KEY", TEST_API_KEY)
    # Force settings reload so the env var takes effect
    new_settings = Settings()
    monkeypatch.setattr(_app_module, "settings", new_settings)
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def client_no_key(monkeypatch):
    """Client where PROCESS_API_KEY is empty (not configured)."""
    monkeypatch.setenv("PROCESS_API_KEY", "")
    new_settings = Settings()
    monkeypatch.setattr(_app_module, "settings", new_settings)
    with TestClient(app) as c:
        yield c


class TestProcessEndpoint:
    """Tests for POST /api/process."""

    def test_sync_with_template(self, client: TestClient):
        """POST with a template returns completed result immediately."""
        resp = client.post(
            "/api/process",
            json={"text": SAMPLE_DOCUMENT, "template": TEMPLATE},
            headers={"X-API-Key": TEST_API_KEY},
        )
        assert resp.status_code == 200

        body = resp.json()
        assert body["status"] == "completed"
        assert body["job_id"]
        assert body["created_at"]
        assert body["completed_at"]

        result = body["result"]
        assert result is not None
        assert isinstance(result["chunks"], list)
        assert len(result["chunks"]) > 0
        assert result["chunk_count"] == len(result["chunks"])
        assert result["template"] is not None

        # Verify chunks contain document content
        all_content = " ".join(c["content"] for c in result["chunks"])
        assert "Definitions" in all_content
        assert "Obligations" in all_content

    def test_async_with_template(self, client: TestClient):
        """POST with mode=async returns a job_id, then poll for results."""
        resp = client.post(
            "/api/process?mode=async",
            json={"text": SAMPLE_DOCUMENT, "template": TEMPLATE},
            headers={"X-API-Key": TEST_API_KEY},
        )
        assert resp.status_code == 200

        body = resp.json()
        assert body["status"] in ("processing", "completed")
        job_id = body["job_id"]
        assert job_id

        # Poll for completion (should be fast since we have a template)
        for _ in range(50):
            poll_resp = client.get(
                f"/api/jobs/{job_id}",
                headers={"X-API-Key": TEST_API_KEY},
            )
            assert poll_resp.status_code == 200
            poll_body = poll_resp.json()
            if poll_body["status"] == "completed":
                break
            time.sleep(0.1)
        else:
            pytest.fail("Job did not complete within timeout")

        assert poll_body["status"] == "completed"
        assert poll_body["result"] is not None
        assert poll_body["result"]["chunk_count"] > 0
        assert poll_body["completed_at"] is not None

    def test_missing_api_key(self, client: TestClient):
        """POST without X-API-Key header returns 401."""
        resp = client.post(
            "/api/process",
            json={"text": SAMPLE_DOCUMENT, "template": TEMPLATE},
        )
        assert resp.status_code == 401

    def test_wrong_api_key(self, client: TestClient):
        """POST with wrong API key returns 401."""
        resp = client.post(
            "/api/process",
            json={"text": SAMPLE_DOCUMENT, "template": TEMPLATE},
            headers={"X-API-Key": "wrong-key"},
        )
        assert resp.status_code == 401

    def test_valid_api_key(self, client: TestClient):
        """POST with correct API key returns 200."""
        resp = client.post(
            "/api/process",
            json={"text": SAMPLE_DOCUMENT, "template": TEMPLATE},
            headers={"X-API-Key": TEST_API_KEY},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "completed"

    def test_config_with_custom_presets(self, client: TestClient):
        """POST with config containing custom_presets uses merged pattern registry."""
        custom_presets = [
            {
                "name": "NUMBERED_CLAUSE",
                "description": "Numbered clauses like 1. 2. 3.",
                "regex": r"^\d+\.\s",
            }
        ]
        template_with_preset = {
            "chunks": [
                {
                    "method": "predefined_split",
                    "pattern_name": "NUMBERED_CLAUSE",
                }
            ]
        }

        resp = client.post(
            "/api/process",
            json={
                "text": SAMPLE_DOCUMENT,
                "template": template_with_preset,
                "config": {"custom_presets": custom_presets},
            },
            headers={"X-API-Key": TEST_API_KEY},
        )
        assert resp.status_code == 200

        body = resp.json()
        assert body["status"] == "completed"
        result = body["result"]
        assert result["chunk_count"] > 0

        # Verify the custom pattern was used to split
        all_content = " ".join(c["content"] for c in result["chunks"])
        assert "Definitions" in all_content

    def test_no_template_no_llm_fixed_mode(self, client: TestClient):
        """POST with fixed chunking mode, no template, uses fixed chunking."""
        resp = client.post(
            "/api/process",
            json={
                "text": SAMPLE_DOCUMENT,
                "config": {"chunking_mode": "fixed", "fixed_chunk_lines": 5},
            },
            headers={"X-API-Key": TEST_API_KEY},
        )
        assert resp.status_code == 200

        body = resp.json()
        assert body["status"] == "completed"
        result = body["result"]
        assert result["chunk_count"] > 0
        assert result["template"] is not None

        # Fixed chunking should produce chunks of roughly 5 lines each
        for chunk in result["chunks"]:
            lines = chunk["content"].split("\n")
            assert len(lines) <= 5

    def test_api_key_not_configured(self, client_no_key: TestClient):
        """POST when PROCESS_API_KEY is not configured returns 500."""
        resp = client_no_key.post(
            "/api/process",
            json={"text": SAMPLE_DOCUMENT, "template": TEMPLATE},
            headers={"X-API-Key": "any-key"},
        )
        assert resp.status_code == 500
        assert "not configured" in resp.json()["detail"]

    def test_llm_config_uses_openai_provider_settings(self, client: TestClient, monkeypatch):
        """POST in LLM mode builds a request-scoped OpenAI client from config."""
        captured: dict[str, object] = {}

        class FakeChunkingClient:
            def __init__(self, settings=None, validator=None, provider=None):
                captured["settings"] = settings
                captured["provider"] = provider

            async def generate(
                self,
                text,
                learned_presets=None,
                max_retries=2,
                chunking_config=None,
                **_kwargs,
            ):
                captured["chunking_config"] = chunking_config
                template = ChunkingTemplate.model_validate(TEMPLATE)
                return GenerationResult(
                    template=template,
                    error=None,
                    tokens_used=0,
                    input_tokens=0,
                    output_tokens=0,
                    latency_ms=0,
                )

            async def close(self):
                captured["closed"] = True

        monkeypatch.setenv("OPENAI_API_KEY", "default-openai-key")
        monkeypatch.setenv("CHUNKING_OPENAI_KEY", "named-openai-key")
        monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://azure.example.com")
        monkeypatch.setattr(_app_module, "ChunkingClient", FakeChunkingClient)

        resp = client.post(
            "/api/process",
            json={
                "text": SAMPLE_DOCUMENT,
                "config": {
                    "chunking_mode": "llm",
                    "llm_provider": "openai",
                    "llm_model": "gpt-5-mini",
                    "reasoning_effort": "low",
                    "llm_api_key_env": "CHUNKING_OPENAI_KEY",
                },
            },
            headers={"X-API-Key": TEST_API_KEY},
        )
        assert resp.status_code == 200

        settings = captured["settings"]
        assert settings is not None
        assert settings.AZURE_OPENAI_ENDPOINT is None
        assert settings.OPENAI_API_BASE is None
        assert settings.OPENAI_API_KEY == "named-openai-key"
        assert settings.MODEL_NAME == "gpt-5-mini"
        assert settings.REASONING_EFFORT == "low"
        assert captured["provider"] == "openai"
        assert captured["chunking_config"]["llm_provider"] == "openai"
        assert captured["closed"] is True


class TestJobsEndpoint:
    """Tests for GET /api/jobs/{job_id}."""

    def test_job_not_found(self, client: TestClient):
        """GET /api/jobs/nonexistent returns 404."""
        resp = client.get(
            "/api/jobs/nonexistent",
            headers={"X-API-Key": TEST_API_KEY},
        )
        assert resp.status_code == 404
