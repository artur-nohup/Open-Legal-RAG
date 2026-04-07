"""Provider-specific anonymisation LLM settings resolution."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Optional


ReasoningEffort = Optional[str]


@dataclass(frozen=True)
class ProviderResolution:
    """Resolved provider settings for one anonymisation request."""

    provider: str
    model_name: str
    reasoning_effort: ReasoningEffort
    api_key: str
    base_url: str | None
    skip_rate_limit: bool


def _env(name: str, fallback: str | None = None) -> str | None:
    value = os.environ.get(name)
    if value:
        return value
    return fallback


def _base_model_name() -> str:
    return _env("MODEL_NAME", _env("LLM_MODEL", "gpt-5-nano")) or "gpt-5-nano"


def _base_reasoning_effort(config: dict[str, Any]) -> ReasoningEffort:
    return config.get("reasoning_effort") or _env("REASONING_EFFORT")


def _resolve_openai_api_key(config: dict[str, Any]) -> str:
    api_key_env = config.get("llm_api_key_env", "OPENAI_API_KEY")
    return os.environ.get(api_key_env, os.environ.get("OPENAI_API_KEY", ""))


def _resolve_azure_api_key(config: dict[str, Any]) -> str:
    api_key_env = config.get("llm_api_key_env")
    if api_key_env:
        return os.environ.get(api_key_env, "")
    return os.environ.get("AZURE_OPENAI_API_KEY", "") or os.environ.get("OPENAI_API_KEY", "")


def resolve_provider_settings(config: dict[str, Any] | None) -> ProviderResolution:
    """Build provider-specific settings based on step_config values."""
    cfg = config or {}
    provider = cfg.get("llm_provider") or os.environ.get("LLM_PROVIDER") or "azure"
    model_name = cfg.get("llm_model") or _base_model_name()
    reasoning_effort = _base_reasoning_effort(cfg)

    if provider == "azure":
        endpoint = cfg.get("llm_endpoint") or _env("AZURE_OPENAI_ENDPOINT", _env("LLM_BASE_URL"))
        if not endpoint:
            raise ValueError("llm_provider=azure requires AZURE_OPENAI_ENDPOINT or legacy LLM_BASE_URL")
        return ProviderResolution(
            provider="azure",
            model_name=model_name,
            reasoning_effort=reasoning_effort,
            api_key=_resolve_azure_api_key(cfg),
            base_url=f"{str(endpoint).rstrip('/')}/openai/v1",
            skip_rate_limit=False,
        )

    if provider == "openai":
        endpoint = cfg.get("llm_endpoint") or _env("OPENAI_API_BASE")
        return ProviderResolution(
            provider="openai",
            model_name=model_name,
            reasoning_effort=reasoning_effort,
            api_key=_resolve_openai_api_key(cfg),
            base_url=str(endpoint).rstrip("/") if endpoint else None,
            skip_rate_limit=False,
        )

    if provider == "qwen":
        endpoint = _env("QWEN_API_BASE")
        if not endpoint:
            raise ValueError("llm_provider=qwen but QWEN_API_BASE env var is not set")
        qwen_model = cfg.get("llm_model") or _env("QWEN_MODEL", model_name) or model_name
        return ProviderResolution(
            provider="qwen",
            model_name=qwen_model,
            reasoning_effort=reasoning_effort if cfg.get("reasoning_effort") else None,
            api_key=os.environ.get("QWEN_API_KEY", ""),
            base_url=str(endpoint).rstrip("/"),
            skip_rate_limit=True,
        )

    if provider == "custom":
        endpoint = cfg.get("llm_endpoint")
        custom_model = cfg.get("llm_model")
        if not endpoint or not custom_model:
            raise ValueError("llm_provider=custom requires llm_endpoint and llm_model in step_config")
        return ProviderResolution(
            provider="custom",
            model_name=str(custom_model),
            reasoning_effort=reasoning_effort,
            api_key=_resolve_openai_api_key(cfg),
            base_url=str(endpoint).rstrip("/"),
            skip_rate_limit=True,
        )

    raise ValueError(f"Unknown llm_provider: {provider}")
