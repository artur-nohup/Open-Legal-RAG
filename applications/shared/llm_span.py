"""Shared Sentry gen_ai.request span helper for manual LLM instrumentation."""

from __future__ import annotations

import json
import os
from contextlib import contextmanager
from typing import Generator

import sentry_sdk


@contextmanager
def llm_request_span(
    model: str,
    *,
    max_tokens: int | None = None,
    temperature: float | None = None,
    reasoning_effort: str | None = None,
    operation_name: str | None = None,
) -> Generator[LLMSpanRecorder, None, None]:
    """Create a gen_ai.request span with standard attributes.

    Usage:
        with llm_request_span("gpt-5-nano") as rec:
            response = client.chat.completions.create(...)
            rec.record_usage(response.usage)
    """
    op_name = operation_name or "chat"
    with sentry_sdk.start_span(op="gen_ai.request", name=f"{op_name} {model}") as span:
        span.set_data("gen_ai.request.model", model)
        if max_tokens is not None:
            span.set_data("gen_ai.request.max_tokens", max_tokens)
        if temperature is not None:
            span.set_data("gen_ai.request.temperature", temperature)
        if reasoning_effort is not None:
            span.set_data("gen_ai.request.reasoning_effort", reasoning_effort)
        if operation_name:
            span.set_data("gen_ai.operation.name", operation_name)

        recorder = LLMSpanRecorder(span)
        yield recorder


class LLMSpanRecorder:
    """Records token usage and response data on a gen_ai.request span."""

    __slots__ = (
        "_span", "_include_prompts",
        "input_tokens", "output_tokens", "reasoning_tokens", "cached_tokens",
        "reasoning_text_chars",
    )

    def __init__(self, span) -> None:
        self._span = span
        self._include_prompts = os.environ.get("SENTRY_INCLUDE_PROMPTS", "false").lower() == "true"
        self.input_tokens = 0
        self.output_tokens = 0
        self.reasoning_tokens = 0
        self.cached_tokens = 0
        self.reasoning_text_chars = 0

    def record_messages(self, messages: list[dict]) -> None:
        """Record input messages on the span (only when prompt logging is enabled)."""
        if not self._include_prompts:
            return
        self._span.set_data("gen_ai.request.messages", json.dumps(messages))

    def record_response(self, content: str | None) -> None:
        """Record response text on the span (only when prompt logging is enabled)."""
        if not self._include_prompts or content is None:
            return
        self._span.set_data("gen_ai.response.text", json.dumps([content]))

    def record_reasoning(self, reasoning_content: str | None) -> None:
        """Record reasoning/thinking text from the response message."""
        if reasoning_content is None:
            return
        self.reasoning_text_chars = len(reasoning_content)
        est_tokens = len(reasoning_content) // 4
        self._span.set_data("gen_ai.usage.reasoning_text_chars", self.reasoning_text_chars)
        self._span.set_data("gen_ai.usage.reasoning_text_est_tokens", est_tokens)
        # If reasoning_tokens wasn't reported by the API, use estimate
        if not self.reasoning_tokens and est_tokens:
            self.reasoning_tokens = est_tokens
            self._span.set_data("gen_ai.usage.output_tokens.reasoning", est_tokens)
            self._span.set_data("gen_ai.usage.output_tokens.reasoning_estimated", True)
        if self._include_prompts:
            self._span.set_data("gen_ai.response.reasoning", reasoning_content[:4000])

    def record_usage(self, usage) -> None:
        """Extract token counts from an OpenAI usage object, including reasoning/cached details."""
        if usage is None:
            return

        self.input_tokens = usage.prompt_tokens or 0
        self.output_tokens = usage.completion_tokens or 0
        total = getattr(usage, "total_tokens", self.input_tokens + self.output_tokens)

        self._span.set_data("gen_ai.usage.input_tokens", self.input_tokens)
        self._span.set_data("gen_ai.usage.output_tokens", self.output_tokens)
        self._span.set_data("gen_ai.usage.total_tokens", total)

        # Reasoning tokens (o-series / reasoning models)
        details = getattr(usage, "completion_tokens_details", None)
        if details:
            self.reasoning_tokens = getattr(details, "reasoning_tokens", 0) or 0
            if self.reasoning_tokens:
                self._span.set_data("gen_ai.usage.output_tokens.reasoning", self.reasoning_tokens)

        # Cached input tokens (prompt caching)
        prompt_details = getattr(usage, "prompt_tokens_details", None)
        if prompt_details:
            self.cached_tokens = getattr(prompt_details, "cached_tokens", 0) or 0
            if self.cached_tokens:
                self._span.set_data("gen_ai.usage.input_tokens.cached", self.cached_tokens)
