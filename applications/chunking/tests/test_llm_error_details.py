from __future__ import annotations

import asyncio
from contextlib import contextmanager

import httpx
import pytest
from openai import APIConnectionError

import agentic_chunker.llm.client as client_module
from agentic_chunker.llm.client import ChunkingClient, _format_exception_with_causes
from agentic_chunker.core.models import ChunkingTemplate
from agentic_chunker.storage.settings import Settings


@contextmanager
def _fake_llm_request_span(*args, **kwargs):
    class _Span:
        reasoning_tokens = 0
        cached_tokens = 0

        def record_messages(self, *_args, **_kwargs):
            return None

        def record_usage(self, *_args, **_kwargs):
            return None

        def record_response(self, *_args, **_kwargs):
            return None

        def record_reasoning(self, *_args, **_kwargs):
            return None

    yield _Span()


class _FakeUsage:
    total_tokens = 10
    prompt_tokens = 6
    completion_tokens = 4


class _FakeMessage:
    def __init__(self):
        self.parsed = ChunkingTemplate.model_validate(
            {"chunks": [{"method": "line_range", "start": 1, "end": None}]}
        )
        self.content = "{}"


class _FakeChoice:
    def __init__(self):
        self.message = _FakeMessage()


class _FakeResponse:
    def __init__(self):
        self.choices = [_FakeChoice()]
        self.usage = _FakeUsage()


def test_format_exception_with_causes_includes_transport_chain():
    request = httpx.Request("POST", "https://example.com/openai/v1/chat/completions")

    try:
        try:
            raise httpx.ConnectError("dns failure", request=request)
        except httpx.ConnectError as cause:
            raise APIConnectionError(request=request) from cause
    except APIConnectionError as exc:
        detail = _format_exception_with_causes(exc)

    assert detail == (
        "APIConnectionError: Connection error. | "
        "caused by ConnectError: dns failure"
    )


def test_generate_returns_original_transport_cause_on_connection_error():
    class _FakeCompletions:
        async def parse(self, **kwargs):
            request = httpx.Request("POST", "https://example.com/openai/v1/chat/completions")
            try:
                raise httpx.ConnectError("socket reset by peer", request=request)
            except httpx.ConnectError as cause:
                raise APIConnectionError(request=request) from cause

    class _FakeChat:
        completions = _FakeCompletions()

    class _FakeBeta:
        chat = _FakeChat()

    class _FakeClient:
        beta = _FakeBeta()

        async def close(self) -> None:
            return None

    settings = Settings(
        OPENAI_API_KEY="test-key",
        AZURE_OPENAI_ENDPOINT=None,
        OPENAI_API_BASE=None,
        MAX_API_RETRIES=0,
        MAX_OUTPUT_TOKENS=100,
        MAX_CONTEXT_TOKENS=10000,
    )
    client = ChunkingClient(settings=settings, provider="openai")
    client._client = _FakeClient()

    result = asyncio.run(client.generate("short text", max_retries=0))

    assert result.template is None
    assert result.error == (
        "APIConnectionError: Connection error. | "
        "caused by ConnectError: socket reset by peer"
    )


def test_generate_recreates_client_after_retryable_error():
    class _Completions:
        def __init__(self, owner, generation):
            self._owner = owner
            self._generation = generation

        async def parse(self, **kwargs):
            self._owner.parse_calls.append(self._generation)
            if self._generation == 1:
                request = httpx.Request("POST", "https://example.com/openai/v1/chat/completions")
                try:
                    raise httpx.ConnectError("temporary tls read failure", request=request)
                except httpx.ConnectError as cause:
                    raise APIConnectionError(request=request) from cause
            return _FakeResponse()

    class _Chat:
        def __init__(self, owner, generation):
            self.completions = _Completions(owner, generation)

    class _Beta:
        def __init__(self, owner, generation):
            self.chat = _Chat(owner, generation)

    class _FakeClient:
        def __init__(self, owner, generation):
            self.beta = _Beta(owner, generation)
            self._owner = owner
            self._generation = generation

        async def close(self) -> None:
            self._owner.closed_generations.append(self._generation)

    class _TestChunkingClient(ChunkingClient):
        def __init__(self, *args, **kwargs):
            self.client_generations = 0
            self.parse_calls = []
            self.closed_generations = []
            super().__init__(*args, **kwargs)

        def _create_api_client(self):
            self.client_generations += 1
            return _FakeClient(self, self.client_generations)

    settings = Settings(
        OPENAI_API_KEY="test-key",
        AZURE_OPENAI_ENDPOINT=None,
        OPENAI_API_BASE=None,
        MAX_API_RETRIES=1,
        MAX_OUTPUT_TOKENS=100,
        MAX_CONTEXT_TOKENS=10000,
    )
    original_span = client_module.llm_request_span
    client_module.llm_request_span = _fake_llm_request_span
    try:
        client = _TestChunkingClient(settings=settings, provider="openai")
        result = asyncio.run(client.generate("short text", max_retries=0))
    finally:
        client_module.llm_request_span = original_span

    assert result.template is not None
    assert result.error is None
    assert client.client_generations == 2
    assert client.parse_calls == [1, 2]
    assert client.closed_generations == [1]


def test_client_rejects_azure_key_without_endpoint():
    settings = Settings(
        OPENAI_API_KEY="",
        AZURE_OPENAI_API_KEY="azure-key",
        AZURE_OPENAI_ENDPOINT=None,
        OPENAI_API_BASE=None,
    )

    with pytest.raises(ValueError, match="AZURE_OPENAI_ENDPOINT"):
        ChunkingClient(settings=settings, provider="azure")


def test_flex_settings_increase_effective_timeouts():
    settings = Settings(
        OPENAI_API_KEY="test-key",
        SERVICE_TIER="flex",
        LLM_TIMEOUT=300.0,
        FLEX_LLM_TIMEOUT=900.0,
        QUEUE_ITEM_TTL=200.0,
    )

    assert settings.uses_flex_processing is True
    assert settings.effective_llm_timeout == 900.0
    assert settings.effective_queue_item_ttl == 1100.0


def test_client_uses_flex_timeout_for_openai():
    settings = Settings(
        OPENAI_API_KEY="test-key",
        SERVICE_TIER="flex",
        LLM_TIMEOUT=300.0,
        FLEX_LLM_TIMEOUT=900.0,
    )

    client = ChunkingClient(settings=settings, provider="openai")
    try:
        assert client._client.timeout.read == 900.0
        assert client._client.timeout.connect == 30.0
    finally:
        asyncio.run(client.close())


def test_generate_sends_service_tier_for_openai_requests():
    class _RecordingCompletions:
        def __init__(self, owner):
            self._owner = owner

        async def parse(self, **kwargs):
            self._owner.calls.append(kwargs)
            return _FakeResponse()

    class _RecordingChat:
        def __init__(self, owner):
            self.completions = _RecordingCompletions(owner)

    class _RecordingBeta:
        def __init__(self, owner):
            self.chat = _RecordingChat(owner)

    class _RecordingClient:
        def __init__(self):
            self.calls = []
            self.beta = _RecordingBeta(self)

        async def close(self) -> None:
            return None

    settings = Settings(
        OPENAI_API_KEY="test-key",
        AZURE_OPENAI_ENDPOINT=None,
        OPENAI_API_BASE=None,
        SERVICE_TIER="flex",
        MAX_API_RETRIES=0,
        MAX_OUTPUT_TOKENS=100,
        MAX_CONTEXT_TOKENS=10000,
    )
    original_span = client_module.llm_request_span
    client_module.llm_request_span = _fake_llm_request_span
    try:
        client = ChunkingClient(settings=settings, provider="openai")
        recording_client = _RecordingClient()
        client._client = recording_client
        asyncio.run(client.generate("short text", max_retries=0))
    finally:
        client_module.llm_request_span = original_span

    assert len(recording_client.calls) == 1
    assert recording_client.calls[0]["service_tier"] == "flex"


def test_generate_omits_temperature_when_unset():
    class _RecordingCompletions:
        def __init__(self, owner):
            self._owner = owner

        async def parse(self, **kwargs):
            self._owner.calls.append(kwargs)
            return _FakeResponse()

    class _RecordingChat:
        def __init__(self, owner):
            self.completions = _RecordingCompletions(owner)

    class _RecordingBeta:
        def __init__(self, owner):
            self.chat = _RecordingChat(owner)

    class _RecordingClient:
        def __init__(self):
            self.calls = []
            self.beta = _RecordingBeta(self)

        async def close(self) -> None:
            return None

    settings = Settings(
        OPENAI_API_KEY="test-key",
        AZURE_OPENAI_ENDPOINT=None,
        OPENAI_API_BASE=None,
        MODEL_NAME="gpt-5.4-mini",
        REASONING_EFFORT="low",
        TEMPERATURE=None,
        MAX_API_RETRIES=0,
        MAX_OUTPUT_TOKENS=100,
        MAX_CONTEXT_TOKENS=10000,
    )
    original_span = client_module.llm_request_span
    client_module.llm_request_span = _fake_llm_request_span
    try:
        client = ChunkingClient(settings=settings, provider="openai")
        recording_client = _RecordingClient()
        client._client = recording_client
        asyncio.run(client.generate("short text", max_retries=0))
    finally:
        client_module.llm_request_span = original_span

    assert len(recording_client.calls) == 1
    assert recording_client.calls[0]["model"] == "gpt-5.4-mini"
    assert recording_client.calls[0]["reasoning_effort"] == "low"
    assert "temperature" not in recording_client.calls[0]
