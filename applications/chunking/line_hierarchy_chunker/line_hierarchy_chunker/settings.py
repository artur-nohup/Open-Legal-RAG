"""Environment-backed settings for the line hierarchy chunker."""

from __future__ import annotations

from pathlib import Path
from typing import Literal, Optional

from pydantic_settings import BaseSettings, SettingsConfigDict

ReasoningEffort = Literal["none", "minimal", "low", "medium", "high", "xhigh"]
ProviderName = Literal["openai", "azure", "custom"]


class Settings(BaseSettings):
    """Application settings loaded from environment variables and .env."""

    model_config = SettingsConfigDict(
        env_prefix="",
        env_file=".env",
        env_file_encoding="utf-8",
    )

    AZURE_OPENAI_API_KEY: str = ""  # Azure OpenAI key (for provider=azure)
    OPENAI_API_KEY: str = ""        # OpenAI platform key (for provider=openai)
    OPENAI_API_BASE: Optional[str] = None
    AZURE_OPENAI_ENDPOINT: Optional[str] = None

    DEFAULT_LLM_PROVIDER: ProviderName = "openai"
    MODEL_NAME: str = "gpt-5-nano"
    REASONING_EFFORT: Optional[ReasoningEffort] = "minimal"
    TEMPERATURE: Optional[float] = None
    MAX_OUTPUT_TOKENS: int = 4000
    MAX_CONTEXT_TOKENS: int = 131072
    LLM_TIMEOUT: float = 180.0
    MAX_API_RETRIES: int = 5
    RETRY_BASE_DELAY: float = 1.0
    RETRY_MAX_DELAY: float = 30.0
    VALIDATION_RETRIES: int = 2

    SPLIT_THRESHOLD_TOKENS: int = 400
    MAX_DEPTH: int = 8
    DISCOVERY_PARALLELISM: int = 32

    API_HOST: str = "0.0.0.0"
    API_PORT: int = 8011
    CORS_ORIGINS: str = "*"
    PROCESS_API_KEY: str = ""

    PROMPT_CATALOG_PATH: Optional[Path] = None

    @property
    def cors_origin_list(self) -> list[str]:
        """Split the comma-separated CORS string into a list."""
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]


settings = Settings()
