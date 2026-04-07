"""Provider-specific chunking LLM settings resolution."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from ..storage.settings import Settings

EXTERNAL_PROVIDERS = frozenset({"qwen", "custom"})


@dataclass(frozen=True)
class ProviderResolution:
    """Resolved provider settings for a chunking request."""

    provider: str
    settings: Settings
    skip_rate_limit: bool


def provider_uses_external_endpoint(provider: str) -> bool:
    """Return whether a provider uses a non-default external endpoint."""
    return provider in EXTERNAL_PROVIDERS


def _base_overrides(config: dict[str, Any]) -> dict[str, Any]:
    overrides: dict[str, Any] = {}

    model = config.get("llm_model")
    if model:
        overrides["MODEL_NAME"] = model

    max_tokens = config.get("max_output_tokens")
    if max_tokens:
        overrides["MAX_OUTPUT_TOKENS"] = int(max_tokens)

    reasoning = config.get("reasoning_effort")
    if reasoning:
        overrides["REASONING_EFFORT"] = reasoning

    if "temperature" in config:
        overrides["TEMPERATURE"] = config["temperature"]

    if "service_tier" in config:
        overrides["SERVICE_TIER"] = config["service_tier"]

    max_context = config.get("max_context_tokens")
    if max_context:
        overrides["MAX_CONTEXT_TOKENS"] = int(max_context)

    return overrides


def _require_value(value: str | None, error_message: str) -> str:
    if value and value.strip():
        return value
    raise ValueError(error_message)


def _default_provider(config: dict[str, Any]) -> str:
    provider = config.get("llm_provider")
    if provider:
        return str(provider)
    return "openai"


def _resolve_api_key(base: Settings, config: dict[str, Any], *, provider: str) -> str:
    api_key_env = config.get("llm_api_key_env")
    if api_key_env:
        api_key = os.environ.get(api_key_env)
        return _require_value(
            api_key,
            f"llm_provider={provider} requires API key env var {api_key_env} to be set",
        )
    return _require_value(
        base.OPENAI_API_KEY,
        f"llm_provider={provider} requires OPENAI_API_KEY to be set",
    )


def resolve_provider_settings(config: dict[str, Any] | None) -> ProviderResolution:
    """Build provider-specific settings based on step_config values."""
    cfg = config or {}
    base = Settings()
    provider = _default_provider(cfg)

    if provider == "azure":
        endpoint = _require_value(
            base.AZURE_OPENAI_ENDPOINT,
            "llm_provider=azure requires AZURE_OPENAI_ENDPOINT to be set",
        )
        api_key = _require_value(
            base.AZURE_OPENAI_API_KEY or base.OPENAI_API_KEY,
            "llm_provider=azure requires AZURE_OPENAI_API_KEY or OPENAI_API_KEY to be set",
        )
        overrides = _base_overrides(cfg)
        overrides.update({
            "AZURE_OPENAI_ENDPOINT": endpoint,
            "OPENAI_API_BASE": None,
            "OPENAI_API_KEY": api_key,
        })
        settings = base.model_copy(update=overrides) if overrides else base
        return ProviderResolution(provider="azure", settings=settings, skip_rate_limit=False)

    if provider == "openai":
        overrides = _base_overrides(cfg)
        overrides.update({
            "AZURE_OPENAI_ENDPOINT": None,
            "OPENAI_API_BASE": None,
            "OPENAI_API_KEY": _resolve_api_key(base, cfg, provider="openai"),
        })
        return ProviderResolution(
            provider="openai",
            settings=base.model_copy(update=overrides),
            skip_rate_limit=False,
        )

    if provider == "qwen":
        qwen_api_base = _require_value(
            base.QWEN_API_BASE,
            "llm_provider=qwen requires QWEN_API_BASE to be set",
        )
        qwen_api_key = _require_value(
            base.QWEN_API_KEY,
            "llm_provider=qwen requires QWEN_API_KEY to be set",
        )
        overrides = _base_overrides(cfg)
        if "MODEL_NAME" not in overrides:
            overrides["MODEL_NAME"] = base.QWEN_MODEL
        if "REASONING_EFFORT" not in overrides:
            overrides["REASONING_EFFORT"] = None
        overrides.update({
            "AZURE_OPENAI_ENDPOINT": None,
            "OPENAI_API_BASE": qwen_api_base,
            "OPENAI_API_KEY": qwen_api_key,
        })
        return ProviderResolution(
            provider="qwen",
            settings=base.model_copy(update=overrides),
            skip_rate_limit=True,
        )

    if provider == "custom":
        endpoint = cfg.get("llm_endpoint")
        model = cfg.get("llm_model")
        if not endpoint or not model:
            raise ValueError(
                "llm_provider=custom requires llm_endpoint and llm_model in step_config"
            )
        overrides = _base_overrides(cfg)
        overrides.update({
            "AZURE_OPENAI_ENDPOINT": None,
            "OPENAI_API_BASE": endpoint,
            "OPENAI_API_KEY": _resolve_api_key(base, cfg, provider="custom"),
            "MODEL_NAME": model,
        })
        return ProviderResolution(
            provider="custom",
            settings=base.model_copy(update=overrides),
            skip_rate_limit=True,
        )

    raise ValueError(f"Unknown llm_provider: {provider}")


def resolve_rechunk_provider_settings(
    config: dict[str, Any] | None,
    *,
    default_resolution: ProviderResolution,
) -> ProviderResolution:
    """Resolve provider settings for recursive rechunking."""
    cfg = dict(config or {})
    env_rechunk_model = os.environ.get("RECHUNK_MODEL")
    mode = cfg.get("rechunk_llm_mode") or "same"
    if mode == "same":
        model_override = env_rechunk_model
        if model_override and model_override != default_resolution.settings.MODEL_NAME:
            return ProviderResolution(
                provider=default_resolution.provider,
                settings=default_resolution.settings.model_copy(
                    update={"MODEL_NAME": model_override}
                ),
                skip_rate_limit=default_resolution.skip_rate_limit,
            )
        return default_resolution
    if mode != "override":
        raise ValueError(f"Unknown rechunk_llm_mode: {mode}")

    if env_rechunk_model and not cfg.get("rechunk_llm_model"):
        cfg["rechunk_llm_model"] = env_rechunk_model

    override_map = {
        "rechunk_llm_provider": "llm_provider",
        "rechunk_llm_model": "llm_model",
        "rechunk_llm_endpoint": "llm_endpoint",
        "rechunk_llm_api_key_env": "llm_api_key_env",
        "rechunk_llm_service_tier": "service_tier",
    }
    for source_key, target_key in override_map.items():
        if cfg.get(source_key):
            cfg[target_key] = cfg[source_key]

    if not cfg.get("llm_provider"):
        cfg["llm_provider"] = default_resolution.provider

    return resolve_provider_settings(cfg)
