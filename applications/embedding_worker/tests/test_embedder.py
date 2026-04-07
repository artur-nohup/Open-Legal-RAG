from __future__ import annotations

import sys
import types

azure_module = types.ModuleType("azure")
identity_module = types.ModuleType("azure.identity")
identity_module.DefaultAzureCredential = object
identity_module.get_bearer_token_provider = lambda *args, **kwargs: None
azure_module.identity = identity_module
sys.modules.setdefault("azure", azure_module)
sys.modules.setdefault("azure.identity", identity_module)

from embedding_worker import embedder


def test_embed_chunks_skips_non_substantive_content_and_uses_explicit_chunk_index(monkeypatch):
    monkeypatch.setattr(
        embedder,
        "_embed_batch",
        lambda client, texts, limiter=None: [[0.1, 0.2, 0.3] for _ in texts],
    )

    result = embedder.embed_chunks(
        client=None,
        chunks_data={
            "chunks": [
                {"chunk_index": 7, "content": "Alpha clause", "chunk_type": "BODY"},
                {"chunk_index": 9, "content": "---", "chunk_type": "BODY"},
                {"chunk_index": 12, "content": "Beta clause", "chunk_type": "BODY"},
            ]
        },
        chunk_types={"BODY"},
    )

    assert result["total_chunks"] == 3
    assert result["embedded_chunks"] == 2
    assert sorted(result["embeddings"]) == ["12", "7"]
