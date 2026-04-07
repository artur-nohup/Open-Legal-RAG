from __future__ import annotations
import logging
import random
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Literal

from openai import (
    APIConnectionError,
    APITimeoutError,
    AsyncOpenAI,
    AuthenticationError,
    BadRequestError,
    InternalServerError,
    NotFoundError,
    RateLimitError,
)

from ..core.config import build_merged_pattern_registry, extend_enums
from ..core.models import ChunkingTemplate, build_models
from ..core.validation import ValidationError, ValidationResult, Validator
from .prompt_builder import (
    annotate_document,
    build_rechunk_prompt,
    build_rechunk_user_message,
    build_system_prompt,
)
from ..storage.settings import Settings, settings as default_settings
try:
    from llm_span import llm_request_span
except ModuleNotFoundError:
    @contextmanager
    def llm_request_span(*args, **kwargs):  # type: ignore[no-redef]
        """Fallback no-op span when shared tracing helpers are unavailable."""
        class _NoopSpan:
            def record_messages(self, *_args, **_kwargs):
                return None

            def record_usage(self, *_args, **_kwargs):
                return None

            def record_response(self, *_args, **_kwargs):
                return None

            def record_reasoning(self, *_args, **_kwargs):
                return None

        yield _NoopSpan()

logger = logging.getLogger(__name__)

_RETRYABLE_ERRORS = (RateLimitError, APITimeoutError, InternalServerError, APIConnectionError)


@dataclass(frozen=True)
class RechunkContext:
    """Context describing the current recursive rechunk target."""

    hierarchy_path: str
    chunk_type: str | None
    max_chars: int


@dataclass
class GenerationResult:
    template: ChunkingTemplate | None
    error: str | None
    tokens_used: int
    input_tokens: int
    output_tokens: int
    latency_ms: float
    validation_errors: list[ValidationError] = field(default_factory=list)
    attempts: int = 1
    reasoning_tokens: int = 0
    cached_input_tokens: int = 0


def _format_exception_with_causes(exc: BaseException) -> str:
    """Render an exception together with its chained root causes."""
    parts: list[str] = []
    seen: set[int] = set()
    current: BaseException | None = exc

    while current is not None and id(current) not in seen:
        seen.add(id(current))
        message = str(current).strip()
        if message:
            parts.append(f"{type(current).__name__}: {message}")
        else:
            parts.append(type(current).__name__)
        current = current.__cause__ or current.__context__

    return " | caused by ".join(parts)


class ChunkingClient:
    def __init__(
        self,
        settings: Settings | None = None,
        validator: Validator | None = None,
        *,
        provider: str = "openai",
    ) -> None:
        self._settings = settings or default_settings
        self._provider = provider
        self._service_tier = self._settings.SERVICE_TIER if self._provider == "openai" else None

        self._client = self._create_api_client()
        self._model = self._settings.MODEL_NAME
        self._max_tokens = self._settings.MAX_OUTPUT_TOKENS
        self._reasoning_effort = self._settings.REASONING_EFFORT
        self._temperature = self._settings.TEMPERATURE
        self._validator = validator or Validator()

        self._max_api_retries = self._settings.MAX_API_RETRIES
        self._retry_base_delay = self._settings.RETRY_BASE_DELAY
        self._retry_max_delay = self._settings.RETRY_MAX_DELAY

    def _create_api_client(self) -> AsyncOpenAI:
        import httpx

        request_timeout = (
            self._settings.effective_llm_timeout
            if self._service_tier == "flex"
            else self._settings.LLM_TIMEOUT
        )
        timeout = httpx.Timeout(request_timeout, connect=30.0)

        if self._provider == "azure":
            if self._settings.AZURE_OPENAI_API_KEY and not self._settings.AZURE_OPENAI_ENDPOINT:
                raise ValueError(
                    "llm_provider=azure requires AZURE_OPENAI_ENDPOINT to be set "
                    "when AZURE_OPENAI_API_KEY is configured"
                )
            endpoint = self._settings.AZURE_OPENAI_ENDPOINT.rstrip("/")
            return AsyncOpenAI(
                base_url=f"{endpoint}/openai/v1",
                api_key=self._settings.AZURE_OPENAI_API_KEY or self._settings.OPENAI_API_KEY,
                max_retries=0,
                timeout=timeout,
            )

        if self._provider in {"custom", "qwen"} and self._settings.OPENAI_API_BASE:
            return AsyncOpenAI(
                base_url=self._settings.OPENAI_API_BASE,
                api_key=self._settings.OPENAI_API_KEY,
                max_retries=0,
                timeout=timeout,
            )

        return AsyncOpenAI(
            api_key=self._settings.OPENAI_API_KEY,
            max_retries=0,
            timeout=timeout,
        )

    async def _reset_api_client(self) -> None:
        """Recreate the underlying API client after transport-level failures."""
        try:
            await self._client.close()
        except Exception:
            logger.warning("Failed to close API client before reset", exc_info=True)
        self._client = self._create_api_client()

    async def generate(
        self,
        text: str,
        learned_presets: list[dict] | None = None,
        max_retries: int = 2,
        chunking_config: dict | None = None,
        validator_override: Validator | None = None,
        generation_mode: Literal["initial", "rechunk"] = "initial",
        rechunk_context: RechunkContext | None = None,
        tracer: Any | None = None,
    ) -> GenerationResult:
        # --- Per-rule config: custom types, presets, additional prompt ---
        custom_chunk_types = None
        custom_presets = None
        additional_prompt = None
        rechunk_additional_prompt = None
        response_format_cls = ChunkingTemplate
        validator = validator_override or self._validator

        if chunking_config:
            custom_chunk_types = chunking_config.get("custom_chunk_types")
            custom_presets = chunking_config.get("custom_presets")
            additional_prompt = chunking_config.get("additional_prompt")
            rechunk_additional_prompt = chunking_config.get("rechunk_additional_prompt")

            if custom_chunk_types or custom_presets:
                ct_enum, pp_enum = extend_enums(custom_chunk_types, custom_presets)
                response_format_cls, *_ = build_models(ct_enum, pp_enum)
                merged_registry = build_merged_pattern_registry(custom_presets)
                if validator_override is None:
                    validator = Validator(pattern_registry=merged_registry)

        system_prompt = build_system_prompt(
            learned_presets,
            custom_chunk_types=custom_chunk_types,
            custom_presets=custom_presets,
        )
        messages = self._build_messages(
            text=text,
            system_prompt=system_prompt,
            additional_prompt=additional_prompt,
            rechunk_additional_prompt=rechunk_additional_prompt,
            generation_mode=generation_mode,
            rechunk_context=rechunk_context,
        )

        if tracer and tracer.enabled:
            tracer.write_llm_request(
                generation_mode,
                messages,
                {
                    "model": self._model,
                    "reasoning_effort": self._reasoning_effort,
                    "service_tier": self._service_tier,
                },
            )

        # Pre-flight token budget check (chars/4 estimate)
        input_chars = sum(len(m.get("content", "")) for m in messages)
        est_input_tokens = input_chars // 4
        max_context = self._settings.MAX_CONTEXT_TOKENS
        if est_input_tokens + self._max_tokens > max_context:
            return GenerationResult(
                template=None,
                error=(
                    f"Document too large: ~{est_input_tokens:,} estimated input tokens "
                    f"+ {self._max_tokens:,} output budget = ~{est_input_tokens + self._max_tokens:,} "
                    f"exceeds {max_context:,} context window. "
                    f"Input text: {len(text):,} chars, request payload: {input_chars:,} chars."
                ),
                tokens_used=0,
                input_tokens=0,
                output_tokens=0,
                latency_ms=0,
                cached_input_tokens=0,
            )

        total_tokens = 0
        total_input_tokens = 0
        total_output_tokens = 0
        total_reasoning_tokens = 0
        total_cached_input_tokens = 0
        start_time = time.perf_counter()
        template = None
        validation = ValidationResult()
        for api_attempt in range(1 + self._max_api_retries):
            try:
                # --- inner loop: validation retries ---
                for attempt in range(1 + max_retries):
                    kwargs: dict = dict(
                        model=self._model,
                        messages=messages,
                        response_format=response_format_cls,
                        max_completion_tokens=self._max_tokens,
                    )
                    if self._temperature is not None:
                        kwargs["temperature"] = self._temperature
                    if self._reasoning_effort:
                        kwargs["reasoning_effort"] = self._reasoning_effort
                    if self._service_tier is not None:
                        kwargs["service_tier"] = self._service_tier

                    with llm_request_span(
                        self._model,
                        max_tokens=self._max_tokens,
                        reasoning_effort=self._reasoning_effort,
                        operation_name="rechunk" if generation_mode == "rechunk" else "chunking",
                    ) as rec:
                        rec.record_messages(messages)
                        response = await self._client.beta.chat.completions.parse(
                            **kwargs,
                        )
                        rec.record_usage(response.usage)
                        if response.choices:
                            rec.record_response(response.choices[0].message.content)
                            reasoning = getattr(response.choices[0].message, "reasoning", None) or getattr(response.choices[0].message, "reasoning_content", None)
                            rec.record_reasoning(reasoning)

                    if not response.choices:
                        # Extract HTTP-level diagnostics from the underlying response
                        http_status = None
                        http_headers = {}
                        raw_resp = getattr(response, "_raw_response", None) or getattr(response, "http_response", None)
                        if raw_resp is not None:
                            http_status = getattr(raw_resp, "status_code", None)
                            raw_headers = getattr(raw_resp, "headers", {})
                            http_headers = {
                                k: v for k, v in raw_headers.items()
                                if k.lower().startswith(("x-", "retry-", "content-"))
                            }

                        # Estimate input size
                        input_chars = sum(len(m.get("content", "")) for m in messages)

                        logger.warning(
                            "API returned empty choices (attempt %d/%d) — "
                            "input_chars=%d, http_status=%s, http_headers=%s, "
                            "usage=%s, model=%s, id=%s, system_fingerprint=%s, raw=%s",
                            attempt + 1,
                            1 + max_retries,
                            input_chars,
                            http_status,
                            http_headers,
                            response.usage,
                            getattr(response, "model", None),
                            getattr(response, "id", None),
                            getattr(response, "system_fingerprint", None),
                            response.model_dump_json(indent=None)[:2000],
                        )
                        if attempt < max_retries:
                            messages.append(
                                {
                                    "role": "user",
                                    "content": (
                                        "Your previous response was empty. "
                                        "Please output a complete ChunkingTemplate."
                                    ),
                                }
                            )
                            continue
                        # All validation retries exhausted with empty responses
                        latency_ms = (time.perf_counter() - start_time) * 1000
                        raw_snippet = response.model_dump_json(indent=None)[:500]
                        return GenerationResult(
                            template=None,
                            error=(
                                f"API returned empty choices after {attempt + 1} attempt(s). "
                                f"input_chars={input_chars}, http_status={http_status}, "
                                f"http_headers={http_headers}. "
                                f"Last response: {raw_snippet}"
                            ),
                            tokens_used=total_tokens,
                            input_tokens=total_input_tokens,
                            output_tokens=total_output_tokens,
                            latency_ms=latency_ms,
                            cached_input_tokens=total_cached_input_tokens,
                        )

                    message = response.choices[0].message
                    template = message.parsed
                    if response.usage:
                        total_tokens += response.usage.total_tokens
                        total_input_tokens += response.usage.prompt_tokens
                        total_output_tokens += response.usage.completion_tokens
                        total_reasoning_tokens += rec.reasoning_tokens
                        total_cached_input_tokens += rec.cached_tokens

                    # --- check for refusal ---
                    if template is None and getattr(message, "refusal", None):
                        latency_ms = (time.perf_counter() - start_time) * 1000
                        return GenerationResult(
                            template=None,
                            error=f"Model refused: {message.refusal}",
                            tokens_used=total_tokens,
                            input_tokens=total_input_tokens,
                            output_tokens=total_output_tokens,
                            latency_ms=latency_ms,
                            cached_input_tokens=total_cached_input_tokens,
                        )

                    # --- trace LLM response ---
                    if tracer and tracer.enabled and template is not None:
                        tracer.write_llm_response(
                            generation_mode,
                            message.content,
                            usage=response.usage.model_dump() if response.usage else None,
                        )

                    # --- validate ---
                    if template is not None:
                        validation = validator.validate(template, text)
                        if tracer and tracer.enabled:
                            tracer.write_validation(generation_mode, validation.passed, validation.errors)
                        if validation.passed:
                            break

                        logger.info(
                            "Attempt %d/%d failed validation with %d error(s)",
                            attempt + 1,
                            1 + max_retries,
                            len(validation.errors),
                        )

                        if attempt < max_retries:
                            assistant_content = (
                                message.content or ""
                            )
                            messages.append(
                                {"role": "assistant", "content": assistant_content}
                            )
                            messages.append(
                                {
                                    "role": "user",
                                    "content": validation.format_for_retry(),
                                }
                            )
                    else:
                        logger.warning(
                            "Attempt %d/%d: parsed template is None (truncated or unparseable)",
                            attempt + 1,
                            1 + max_retries,
                        )
                        if attempt < max_retries:
                            messages.append(
                                {
                                    "role": "user",
                                    "content": (
                                        "Your previous response was truncated and "
                                        "could not be parsed. Please output a "
                                        "complete ChunkingTemplate."
                                    ),
                                }
                            )

                # Inner loop finished (validation retries exhausted or passed) — done
                break

            except (AuthenticationError, BadRequestError, NotFoundError):
                # Non-retryable — fail immediately
                raise

            except _RETRYABLE_ERRORS as exc:
                error_detail = _format_exception_with_causes(exc)
                if api_attempt >= self._max_api_retries:
                    latency_ms = (time.perf_counter() - start_time) * 1000
                    logger.error(
                        "API request failed after %d/%d attempt(s): %s",
                        api_attempt + 1,
                        1 + self._max_api_retries,
                        error_detail,
                        exc_info=exc,
                    )
                    return GenerationResult(
                        template=None,
                        error=error_detail,
                        tokens_used=total_tokens,
                        input_tokens=total_input_tokens,
                        output_tokens=total_output_tokens,
                        latency_ms=latency_ms,
                        cached_input_tokens=total_cached_input_tokens,
                    )

                await self._reset_api_client()
                delay = self._calculate_backoff(exc, api_attempt)
                logger.warning(
                    "API attempt %d/%d failed, retrying in %.1fs: %s",
                    api_attempt + 1,
                    1 + self._max_api_retries,
                    delay,
                    error_detail,
                )
                await _async_sleep(delay)

            except Exception as exc:
                latency_ms = (time.perf_counter() - start_time) * 1000
                return GenerationResult(
                    template=None,
                    error=str(exc),
                    tokens_used=total_tokens,
                    input_tokens=total_input_tokens,
                    output_tokens=total_output_tokens,
                    latency_ms=latency_ms,
                    cached_input_tokens=total_cached_input_tokens,
                )

        latency_ms = (time.perf_counter() - start_time) * 1000

        # Determine error message when template is still None
        error: str | None = None
        if template is None:
            if validation.errors:
                error = f"Validation failed after {attempt + 1} attempt(s): {validation.format_for_retry()}"
            else:
                error = f"Model returned unparseable response after {attempt + 1} attempt(s)"

        result = GenerationResult(
            template=template,
            error=error,
            tokens_used=total_tokens,
            input_tokens=total_input_tokens,
            output_tokens=total_output_tokens,
            latency_ms=latency_ms,
            validation_errors=validation.errors,
            attempts=attempt + 1,  # noqa: F821 — loop var is always bound
            reasoning_tokens=total_reasoning_tokens,
            cached_input_tokens=total_cached_input_tokens,
        )
        logger.info(
            "LLM generation stage=%s model=%s attempts=%d cached_input_tokens=%d",
            generation_mode,
            self._model,
            result.attempts,
            result.cached_input_tokens,
        )
        return result

    def _build_messages(
        self,
        *,
        text: str,
        system_prompt: str,
        additional_prompt: str | None,
        rechunk_additional_prompt: str | None,
        generation_mode: Literal["initial", "rechunk"],
        rechunk_context: RechunkContext | None,
    ) -> list[dict[str, str]]:
        messages: list[dict[str, str]] = [
            {"role": "system", "content": system_prompt},
        ]
        if generation_mode == "rechunk":
            if rechunk_context is None:
                raise ValueError("rechunk_context is required when generation_mode='rechunk'")
            messages.append(
                {
                    "role": "system",
                    "content": build_rechunk_prompt(rechunk_context.max_chars),
                }
            )
        if additional_prompt:
            messages.append({"role": "system", "content": additional_prompt})
        if generation_mode == "rechunk" and rechunk_additional_prompt:
            messages.append({"role": "system", "content": rechunk_additional_prompt})

        if generation_mode == "rechunk":
            messages.append(
                {
                    "role": "user",
                    "content": build_rechunk_user_message(
                        text,
                        max_chars=rechunk_context.max_chars,
                        chunk_type=rechunk_context.chunk_type,
                        hierarchy_path=rechunk_context.hierarchy_path,
                    ),
                }
            )
        else:
            messages.append({"role": "user", "content": annotate_document(text)})
        return messages

    def _calculate_backoff(self, exc: Exception, attempt: int) -> float:
        """Calculate retry delay, respecting Retry-After when available."""
        if isinstance(exc, RateLimitError) and exc.response is not None:
            retry_after = exc.response.headers.get("Retry-After")
            if retry_after is not None:
                try:
                    return float(retry_after)
                except (ValueError, TypeError):
                    pass

        max_delay = min(self._retry_base_delay * (2 ** attempt), self._retry_max_delay)
        return random.uniform(0, max_delay)

    async def close(self) -> None:
        await self._client.close()


async def _async_sleep(seconds: float) -> None:
    """Thin wrapper so tests can mock sleep without importing asyncio."""
    import asyncio
    await asyncio.sleep(seconds)
