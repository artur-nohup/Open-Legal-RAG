from __future__ import annotations

from anonymisation_worker_v2.provider_settings import resolve_provider_settings


def test_openai_provider_uses_named_api_key_env(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "default-openai-key")
    monkeypatch.setenv("CUSTOM_OPENAI_KEY", "named-openai-key")

    resolution = resolve_provider_settings(
        {
            "llm_provider": "openai",
            "llm_model": "gpt-5-mini",
            "llm_api_key_env": "CUSTOM_OPENAI_KEY",
            "reasoning_effort": "low",
        }
    )

    assert resolution.provider == "openai"
    assert resolution.api_key == "named-openai-key"
    assert resolution.base_url is None
    assert resolution.model_name == "gpt-5-mini"
    assert resolution.reasoning_effort == "low"
    assert resolution.skip_rate_limit is False


def test_azure_provider_falls_back_to_legacy_envs(monkeypatch) -> None:
    monkeypatch.delenv("AZURE_OPENAI_ENDPOINT", raising=False)
    monkeypatch.setenv("LLM_BASE_URL", "https://legacy.azure.example.com")
    monkeypatch.delenv("MODEL_NAME", raising=False)
    monkeypatch.setenv("LLM_MODEL", "gpt-5-legacy")
    monkeypatch.setenv("OPENAI_API_KEY", "azure-fallback-key")

    resolution = resolve_provider_settings({"llm_provider": "azure"})

    assert resolution.provider == "azure"
    assert resolution.base_url == "https://legacy.azure.example.com/openai/v1"
    assert resolution.model_name == "gpt-5-legacy"
    assert resolution.api_key == "azure-fallback-key"


def test_custom_provider_requires_endpoint_and_model() -> None:
    try:
        resolve_provider_settings({"llm_provider": "custom"})
    except ValueError as exc:
        assert "llm_provider=custom requires llm_endpoint and llm_model" in str(exc)
    else:
        raise AssertionError("custom provider should require llm_endpoint and llm_model")
