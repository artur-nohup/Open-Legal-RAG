"""Centralised environment variable configuration using pydantic-settings."""

from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

ReasoningEffort = Literal["none", "minimal", "low", "medium", "high", "xhigh"]
ServiceTier = Literal["auto", "default", "flex", "priority", "scale"]


class Settings(BaseSettings):
    """Application settings loaded from environment variables and .env file."""

    model_config = SettingsConfigDict(
        env_prefix="",
        env_file=".env",
        env_file_encoding="utf-8",
    )

    # OpenAI / LLM Configuration
    AZURE_OPENAI_API_KEY: str = ""  # Azure OpenAI key (for provider=azure)
    OPENAI_API_KEY: str = ""        # OpenAI platform key (for provider=openai)
    OPENAI_API_BASE: str | None = None
    AZURE_OPENAI_ENDPOINT: str | None = None
    AZURE_API_VERSION: str = "2024-10-21"
    MODEL_NAME: str = "gpt-5.4-mini"
    REASONING_EFFORT: ReasoningEffort | None = "low"
    TEMPERATURE: float | None = None
    SERVICE_TIER: ServiceTier | None = None

    # Processing Configuration
    CHUNKING_MODE: Literal["llm", "fixed"] = "llm"
    FIXED_CHUNK_LINES: int = 30
    BATCH_SIZE: int = 5
    MAX_OUTPUT_TOKENS: int = 60000
    MAX_CONTEXT_TOKENS: int = 131072

    # Queue Configuration
    QUEUE_WORKERS: int = 20
    QUEUE_MAX_SIZE: int = 20
    QUEUE_ITEM_TTL: float = 200.0

    # LLM Retry Configuration
    MAX_API_RETRIES: int = 10
    RETRY_BASE_DELAY: float = 1.0
    RETRY_MAX_DELAY: float = 120.0
    LLM_TIMEOUT: float = 600.0  # seconds; OpenAI SDK httpx timeout
    FLEX_LLM_TIMEOUT: float = 900.0

    # Storage Configuration
    DATA_DIR: Path = Path("./data/chunker_output")

    # API Configuration
    ENABLE_WEB_UI: bool = False
    API_HOST: str = "0.0.0.0"
    API_PORT: int = 8000
    CORS_ORIGINS: str = "*"
    PROCESS_API_KEY: str = ""

    # Regex Learning Configuration
    REGEX_PROMOTION_THRESHOLD: int = 3
    REGEX_TOP_N: int = 10

    # Qwen / RunPod provider defaults
    QWEN_API_BASE: str = ""
    QWEN_API_KEY: str = ""
    QWEN_MODEL: str = "Qwen/Qwen3.5-35B-A3B-GPTQ-Int4"

    # Rechunking Configuration (oversized chunk re-splitting)
    RECHUNK_ENABLED: bool = True
    RECHUNK_MODEL: str = "gpt-5.4-nano"
    RECHUNK_MAX_CHUNK_CHARS: int = 8000  # ~2000 tokens × 4 chars/token
    RECHUNK_MAX_DEPTH: int = 3
    RECHUNK_VALIDATION_RETRIES: int = 2
    RECHUNK_PARALLELISM: int = 4

    # Debug tracing (local only — leave empty in production)
    CHUNKING_DEBUG_DIR: str = ""

    # Token Pricing Configuration (per 1 million tokens)
    INPUT_TOKEN_PRICE_PER_MILLION: float = 0.15
    OUTPUT_TOKEN_PRICE_PER_MILLION: float = 0.60

    @property
    def cors_origin_list(self) -> list[str]:
        """Split CORS_ORIGINS string into a list of origins."""
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]

    @property
    def uses_flex_processing(self) -> bool:
        return self.SERVICE_TIER == "flex"

    @property
    def effective_llm_timeout(self) -> float:
        """Use the larger Flex timeout when Flex processing is enabled."""
        if self.uses_flex_processing:
            return max(self.LLM_TIMEOUT, self.FLEX_LLM_TIMEOUT)
        return self.LLM_TIMEOUT

    @property
    def effective_queue_item_ttl(self) -> float:
        """Keep queue TTL above request timeout when Flex is enabled."""
        if self.uses_flex_processing:
            return max(self.QUEUE_ITEM_TTL, self.QUEUE_ITEM_TTL + self.effective_llm_timeout)
        return self.QUEUE_ITEM_TTL


settings = Settings()
