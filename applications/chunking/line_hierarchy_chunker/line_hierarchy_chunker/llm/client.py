"""OpenAI client wrapper for structured hierarchy discovery."""

from __future__ import annotations

import asyncio
import random

from openai import (
    APIConnectionError,
    APITimeoutError,
    AsyncOpenAI,
    InternalServerError,
    RateLimitError,
)

from ..core.boundaries import resolve_boundary_positions
from ..settings import Settings
from .models import FragmentBoundaryResponse, NextLevelResponse
from .prompts import (
    build_fragment_system_prompt,
    build_fragment_user_message,
    build_line_level_system_prompt,
    build_line_level_user_message,
)

_RETRYABLE_ERRORS = (RateLimitError, APITimeoutError, InternalServerError, APIConnectionError)


class HierarchyLLMClient:
    """Thin wrapper around the OpenAI structured output API."""

    def __init__(self, settings: Settings, *, provider: str) -> None:
        self._settings = settings
        self._provider = provider

        import httpx

        timeout = httpx.Timeout(self._settings.LLM_TIMEOUT, connect=30.0)

        if self._provider == "azure":
            if not self._settings.AZURE_OPENAI_ENDPOINT:
                raise ValueError("AZURE_OPENAI_ENDPOINT is required when provider=azure")
            endpoint = self._settings.AZURE_OPENAI_ENDPOINT.rstrip("/")
            self._client = AsyncOpenAI(
                base_url=f"{endpoint}/openai/v1",
                api_key=self._settings.AZURE_OPENAI_API_KEY or self._settings.OPENAI_API_KEY,
                max_retries=0,
                timeout=timeout,
            )
        elif self._settings.OPENAI_API_BASE:
            self._client = AsyncOpenAI(
                base_url=self._settings.OPENAI_API_BASE,
                api_key=self._settings.OPENAI_API_KEY,
                max_retries=0,
                timeout=timeout,
            )
        else:
            self._client = AsyncOpenAI(
                api_key=self._settings.OPENAI_API_KEY,
                max_retries=0,
                timeout=timeout,
            )

    async def close(self) -> None:
        """Close the underlying async client."""
        await self._client.close()

    async def detect_next_level(
        self,
        text: str,
        *,
        depth: int,
        global_start_line: int,
        global_end_line: int,
        token_estimate: int,
        catalog_path: str | None = None,
        custom_chunk_types: list[dict] | None = None,
        additional_prompt: str | None = None,
        current_chunk_type: str | None = None,
        stop_chunk_types: set[str] | None = None,
    ) -> NextLevelResponse:
        """Detect the next child hierarchy level inside a line-based scope."""
        allowed_chunk_types = {
            str(chunk_type["name"]) for chunk_type in (custom_chunk_types or [])
        }
        messages = [
            {
                "role": "system",
                "content": build_line_level_system_prompt(
                    catalog_path=catalog_path,
                    custom_chunk_types=custom_chunk_types,
                    additional_prompt=additional_prompt,
                    current_chunk_type=current_chunk_type,
                ),
            },
            {
                "role": "user",
                "content": build_line_level_user_message(
                    text,
                    depth=depth,
                    global_start_line=global_start_line,
                    global_end_line=global_end_line,
                    token_estimate=token_estimate,
                    current_chunk_type=current_chunk_type,
                    stop_chunk_types=stop_chunk_types,
                ),
            },
        ]
        return await self._run_structured(
            messages=messages,
            response_format=NextLevelResponse,
            validate=lambda parsed: self._validate_next_level(
                parsed,
                text,
                allowed_chunk_types,
            ),
        )

    async def split_single_line(
        self,
        text: str,
        *,
        line_number: int,
        token_estimate: int,
        split_threshold_tokens: int,
        catalog_path: str | None = None,
    ) -> FragmentBoundaryResponse:
        """Split a single long line into sub-line fragments."""
        messages = [
            {
                "role": "system",
                "content": build_fragment_system_prompt(catalog_path),
            },
            {
                "role": "user",
                "content": build_fragment_user_message(
                    text,
                    line_number=line_number,
                    token_estimate=token_estimate,
                    split_threshold_tokens=split_threshold_tokens,
                ),
            },
        ]
        return await self._run_structured(
            messages=messages,
            response_format=FragmentBoundaryResponse,
            validate=lambda parsed: self._validate_fragment_split(parsed, text),
        )

    async def _run_structured(self, *, messages, response_format, validate):
        """Execute one structured output request with retry + validation feedback."""
        max_api_retries = max(0, self._settings.MAX_API_RETRIES)
        for api_attempt in range(max_api_retries + 1):
            working_messages = list(messages)
            try:
                for validation_attempt in range(self._settings.VALIDATION_RETRIES + 1):
                    kwargs = {
                        "model": self._settings.MODEL_NAME,
                        "messages": working_messages,
                        "response_format": response_format,
                        "max_completion_tokens": self._settings.MAX_OUTPUT_TOKENS,
                    }
                    if self._settings.TEMPERATURE is not None:
                        kwargs["temperature"] = self._settings.TEMPERATURE
                    if self._settings.REASONING_EFFORT:
                        kwargs["reasoning_effort"] = self._settings.REASONING_EFFORT

                    response = await self._client.beta.chat.completions.parse(**kwargs)
                    if not response.choices:
                        raise ValueError("The model returned no choices")

                    message = response.choices[0].message
                    parsed = message.parsed
                    if parsed is None:
                        refusal = getattr(message, "refusal", None)
                        raise ValueError(refusal or "The model did not return a structured result")

                    validation_error = validate(parsed)
                    if validation_error is None:
                        return parsed

                    if validation_attempt >= self._settings.VALIDATION_RETRIES:
                        raise ValueError(validation_error)

                    working_messages.append(
                        {"role": "assistant", "content": message.content or ""}
                    )
                    working_messages.append(
                        {
                            "role": "user",
                            "content": (
                                "Your previous response was invalid: "
                                f"{validation_error}. Return a corrected response."
                            ),
                        }
                    )
            except _RETRYABLE_ERRORS:
                if api_attempt >= max_api_retries:
                    raise
                await asyncio.sleep(self._backoff_delay(api_attempt))
        raise RuntimeError("Structured output request failed unexpectedly")

    def _backoff_delay(self, api_attempt: int) -> float:
        base = self._settings.RETRY_BASE_DELAY * (2 ** api_attempt)
        capped = min(base, self._settings.RETRY_MAX_DELAY)
        return capped + random.uniform(0, 0.25 * capped)

    @staticmethod
    def _validate_next_level(
        parsed: NextLevelResponse,
        text: str,
        allowed_chunk_types: set[str],
    ) -> str | None:
        line_count = len(text.split("\n"))
        if not parsed.should_split:
            return None

        segments = parsed.segments
        if len(segments) < 2:
            return "should_split=true requires at least two segments"

        expected_start = 1
        for index, segment in enumerate(segments, start=1):
            if segment.start_line != expected_start:
                return (
                    f"segment {index} must start at local line {expected_start}, "
                    f"not {segment.start_line}"
                )
            if segment.end_line < segment.start_line:
                return (
                    f"segment {index} has start_line={segment.start_line} and "
                    f"end_line={segment.end_line}, but end_line must be >= start_line"
                )
            if segment.end_line > line_count:
                return (
                    f"segment {index} ends at local line {segment.end_line}, "
                    f"but the scope only has {line_count} lines"
                )
            if segment.chunk_type and allowed_chunk_types and segment.chunk_type not in allowed_chunk_types:
                return (
                    f"segment {index} uses unsupported chunk_type {segment.chunk_type!r}. "
                    "Use only the configured chunk types."
                )
            expected_start = segment.end_line + 1

        if expected_start != line_count + 1:
            return "segments must cover the full scope through the last local line"

        return None

    @staticmethod
    def _validate_fragment_split(parsed: FragmentBoundaryResponse, text: str) -> str | None:
        if not parsed.should_split:
            return None

        if not parsed.boundaries:
            return "should_split=true requires at least one boundary"

        try:
            positions = resolve_boundary_positions(text, parsed.boundaries)
        except ValueError as exc:
            return str(exc)

        fragments: list[str] = []
        if positions and positions[0] > 0:
            fragments.append(text[:positions[0]])
        for index, start in enumerate(positions):
            end = positions[index + 1] if index + 1 < len(positions) else len(text)
            fragments.append(text[start:end])

        non_empty = [fragment for fragment in fragments if fragment.strip()]
        if len(non_empty) < 2:
            return "fragment boundaries must create at least two non-empty fragments"

        if max(len(fragment) for fragment in non_empty) >= len(text):
            return "fragment split did not make the line smaller"

        return None
