from __future__ import annotations

import sys

from fastapi.testclient import TestClient

from line_hierarchy_chunker.core.models import ChunkNode, ChunkingRun, ChunkingStats
from line_hierarchy_chunker.settings import Settings

from line_hierarchy_chunker.api.app import app

_app_module = sys.modules["line_hierarchy_chunker.api.app"]


class FakeLLMClient:
    def __init__(self, *args, **kwargs):
        self.closed = False

    async def close(self) -> None:
        self.closed = True


class FakeChunker:
    def __init__(self, *args, **kwargs):
        pass

    async def chunk_text(self, text: str) -> ChunkingRun:
        child = ChunkNode(
            content=text,
            start_line=1,
            end_line=2,
            start_char=0,
            end_char=len(text),
            depth=1,
            hierarchy_path="0.0",
            span_type="line",
            creation_method="line_level",
            level_name="section",
            label="Body",
            pattern_family="numbered",
            chunk_type="REST",
            rule_type="line_range",
            pattern_used="lines 1-2",
            token_estimate=max(1, len(text) // 4),
        )
        root = ChunkNode(
            content=text,
            start_line=1,
            end_line=2,
            start_char=0,
            end_char=len(text),
            depth=0,
            hierarchy_path="0",
            span_type="line",
            creation_method="root",
            level_name="document",
            rule_type="line_range",
            pattern_used="lines 1-2",
            token_estimate=max(1, len(text) // 4),
            children=[child],
        )
        return ChunkingRun(
            root=root,
            stats=ChunkingStats(line_level_calls=1, fragment_calls=0),
        )


def test_process_endpoint(monkeypatch) -> None:
    monkeypatch.setattr(_app_module, "HierarchyLLMClient", FakeLLMClient)
    monkeypatch.setattr(_app_module, "LineHierarchyChunker", FakeChunker)
    monkeypatch.setattr(_app_module, "settings", Settings(PROCESS_API_KEY="test-key"))

    with TestClient(app) as client:
        response = client.post(
            "/api/process",
            json={"text": "1. Title\n2. Body"},
            headers={"X-API-Key": "test-key"},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "completed"
    assert body["result"]["chunk_count"] == 1
    assert body["result"]["stats"]["line_level_calls"] == 1
    assert body["result"]["chunks"][0]["hierarchy_path"] == "0.0"
    assert body["result"]["chunks"][0]["chunk_type"] == "REST"
    assert body["result"]["nodes"][0]["hierarchy_path"] == "0"
    assert body["result"]["template"]["chunks"][0]["chunk_type"] == "REST"


def test_process_endpoint_executes_template(monkeypatch) -> None:
    monkeypatch.setattr(_app_module, "settings", Settings(PROCESS_API_KEY="test-key"))

    with TestClient(app) as client:
        response = client.post(
            "/api/process",
            json={
                "text": "Before\nWarranty",
                "template": {
                    "chunks": [
                        {"method": "line_range", "start": 1, "end": 1, "chunk_type": "REST"},
                        {"method": "line_range", "start": 2, "end": 2, "chunk_type": "WARRANTY"},
                    ]
                },
            },
            headers={"X-API-Key": "test-key"},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "completed"
    assert body["result"]["chunk_count"] == 2
    assert [chunk["chunk_type"] for chunk in body["result"]["chunks"]] == ["REST", "WARRANTY"]
    assert [chunk["content"] for chunk in body["result"]["chunks"]] == ["Before", "Warranty"]
