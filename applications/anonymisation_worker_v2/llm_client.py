"""OpenAI-compatible anonymisation client with provider resolution and retry."""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Any

from openai import OpenAI, RateLimitError, APITimeoutError, APIConnectionError, InternalServerError
from tenacity import (
    Retrying,
    retry_if_exception_type,
    stop_after_delay,
    wait_random_exponential,
    before_sleep_log,
)

from llm_span import llm_request_span
from rate_limiter import AdaptiveRateLimiter, estimate_tokens

from .provider_settings import ProviderResolution, resolve_provider_settings

logger = logging.getLogger(__name__)

TRANSIENT_ERRORS = (RateLimitError, APITimeoutError, APIConnectionError, InternalServerError)


@dataclass(frozen=True)
class LLMRuntime:
    """Resolved LLM runtime for one anonymisation request."""

    client: OpenAI
    provider: str
    model_name: str
    reasoning_effort: str | None
    skip_rate_limit: bool


_CLIENT_CACHE: dict[tuple[str, str | None, str], OpenAI] = {}
_CLIENT_CACHE_LOCK = threading.Lock()


def _cache_key(resolution: ProviderResolution) -> tuple[str, str | None, str]:
    return (resolution.provider, resolution.base_url, resolution.api_key)


def _build_client(resolution: ProviderResolution) -> OpenAI:
    kwargs: dict[str, Any] = {"api_key": resolution.api_key, "max_retries": 0}
    if resolution.base_url:
        kwargs["base_url"] = resolution.base_url
    return OpenAI(**kwargs)


def get_llm_runtime(config: dict | None = None) -> LLMRuntime:
    """Resolve provider settings and return a cached client/runtime bundle."""
    resolution = resolve_provider_settings(config)
    key = _cache_key(resolution)
    with _CLIENT_CACHE_LOCK:
        client = _CLIENT_CACHE.get(key)
        if client is None:
            client = _build_client(resolution)
            _CLIENT_CACHE[key] = client
    return LLMRuntime(
        client=client,
        provider=resolution.provider,
        model_name=resolution.model_name,
        reasoning_effort=resolution.reasoning_effort,
        skip_rate_limit=resolution.skip_rate_limit,
    )


def _before_sleep_with_limiter(limiter: AdaptiveRateLimiter | None):
    """Create a before_sleep callback that records 429s on the rate limiter."""

    def callback(retry_state):
        exc = retry_state.outcome.exception()
        if limiter and isinstance(exc, RateLimitError):
            retry_after = getattr(exc, "retry_after", None) or 1.0
            limiter.record_429(retry_after)
        before_sleep_log(logger, logging.WARNING)(retry_state)

    return callback


def call_llm(
    runtime: LLMRuntime,
    system_prompt: str,
    user_content: str,
    limiter: AdaptiveRateLimiter | None = None,
) -> dict:
    """Call the configured LLM with structured JSON output and retry."""
    retryer = Retrying(
        wait=wait_random_exponential(multiplier=1, max=120),
        stop=stop_after_delay(300),
        retry=retry_if_exception_type(TRANSIENT_ERRORS),
        before_sleep=_before_sleep_with_limiter(limiter),
        reraise=True,
    )
    return retryer(_call_llm_inner, runtime, system_prompt, user_content, limiter)


def _call_llm_inner(
    runtime: LLMRuntime,
    system_prompt: str,
    user_content: str,
    limiter: AdaptiveRateLimiter | None,
) -> dict:
    """Execute a single LLM call with rate-limiter integration."""
    estimated = estimate_tokens(system_prompt + user_content, completion_estimate=500)
    if limiter:
        limiter.acquire(estimated)

    kwargs: dict[str, Any] = {
        "model": runtime.model_name,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        "response_format": {"type": "json_object"},
    }
    if runtime.reasoning_effort:
        kwargs["reasoning_effort"] = runtime.reasoning_effort

    with llm_request_span(
        runtime.model_name,
        reasoning_effort=runtime.reasoning_effort,
        operation_name="anonymisation",
    ) as rec:
        raw = runtime.client.chat.completions.with_raw_response.create(**kwargs)
        response = raw.parse()
        rec.record_usage(response.usage)

    if limiter:
        limiter.record_response(raw.headers, response.usage)

    content = response.choices[0].message.content or "{}"
    usage = response.usage

    return {
        "content": content,
        "prompt_tokens": usage.prompt_tokens if usage else 0,
        "completion_tokens": usage.completion_tokens if usage else 0,
    }
