"""Azure OpenAI embedding integration.

Filters chunks by eligible chunk_type, batch-embeds eligible texts,
and returns an ES dense_vector compatible output dict.

Rate limits are handled via tenacity exponential backoff — when Azure OpenAI
returns 429, we retry with jitter up to 5 minutes.  This lets a single
high-concurrency worker saturate the API without crashing on rate limit spikes.
"""

import logging
import os

from openai import AzureOpenAI, RateLimitError, APITimeoutError, APIConnectionError, InternalServerError
from azure.identity import DefaultAzureCredential, get_bearer_token_provider
from tenacity import (
    Retrying,
    retry_if_exception_type,
    stop_after_delay,
    wait_random_exponential,
    before_sleep_log,
)
from rate_limiter import AdaptiveRateLimiter, estimate_tokens

# Transient error types that should be retried via the queue (not marked as permanent failures)
TRANSIENT_ERRORS = (
    RateLimitError,
    APITimeoutError,
    APIConnectionError,
    InternalServerError,
    ConnectionError,
    TimeoutError,
)

logger = logging.getLogger(__name__)

EMBEDDING_MODEL = os.environ.get("EMBEDDING_MODEL", "text-embedding-3-small")
EMBED_BATCH_SIZE = int(os.environ.get("EMBED_BATCH_SIZE", "128"))
LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "")

# Token limit guard: text-embedding-3-small has an 8191 token limit.
# 7000 tokens gives ~14.5% safety margin.  chars/4 is conservative for
# German legal text (actual ratio is typically higher).
MAX_EMBED_TOKENS = int(os.environ.get("MAX_EMBED_TOKENS", "7000"))
MAX_EMBED_CHARS = MAX_EMBED_TOKENS * 4


def _has_substantive_content(text: str | None) -> bool:
    if not text:
        return False
    return any(char.isalnum() for char in text)


def _truncate_oversized(text: str, max_chars: int) -> tuple[str, bool]:
    """Truncate text to max_chars at a word boundary.

    Returns (text, was_truncated).  The beginning of a legal clause is more
    valuable for search retrieval than nothing at all.
    """
    if len(text) <= max_chars:
        return text, False
    truncated = text[:max_chars]
    # Cut at last whitespace to avoid splitting mid-word
    last_space = truncated.rfind(" ")
    if last_space > max_chars // 2:
        truncated = truncated[:last_space]
    return truncated, True


def create_embedding_client() -> AzureOpenAI:
    """Create an Azure OpenAI client using managed identity."""
    token_provider = get_bearer_token_provider(
        DefaultAzureCredential(),
        "https://cognitiveservices.azure.com/.default",
    )
    return AzureOpenAI(
        azure_endpoint=LLM_BASE_URL,
        azure_ad_token_provider=token_provider,
        api_version="2024-10-21",
        max_retries=0,
    )


def _before_sleep(limiter):
    """Create a before_sleep callback that records 429s on the rate limiter."""
    log_callback = before_sleep_log(logger, logging.WARNING)

    def callback(retry_state):
        exc = retry_state.outcome.exception()
        if limiter and isinstance(exc, RateLimitError):
            retry_after = getattr(exc, "retry_after", None) or 1.0
            limiter.record_429(retry_after)
        log_callback(retry_state)
    return callback


def _embed_batch(client: AzureOpenAI, texts: list[str],
                 limiter: AdaptiveRateLimiter | None = None) -> list[list[float]]:
    """Embed a single batch with rate limiting and raw response access."""
    estimated = estimate_tokens("".join(texts))
    if limiter:
        limiter.acquire(estimated)

    raw = client.embeddings.with_raw_response.create(
        input=texts,
        model=EMBEDDING_MODEL,
    )
    result = raw.parse()

    if limiter:
        limiter.record_response(raw.headers, result.usage)

    return [item.embedding for item in result.data]


def embed_chunks(client: AzureOpenAI, chunks_data: dict, chunk_types: set[str] | None = None,
                 limiter: AdaptiveRateLimiter | None = None) -> dict:
    """Embed eligible chunks and return ES-compatible output.

    Args:
        client: Azure OpenAI client instance.
        chunks_data: Dict loaded from chunking_runs + chunking_outputs containing
            a "chunks" list with "chunk_type" and "content" fields.
        chunk_types: Set of chunk types to embed. None means embed all chunks.

    Returns:
        Dict with model info, counts, and embeddings keyed by chunk index.
    """
    chunks = chunks_data.get("chunks", [])
    total_chunks = len(chunks)

    # Identify eligible chunks, truncating oversized texts
    eligible: list[tuple[int, str]] = []
    truncated_chunks = 0
    for i, chunk in enumerate(chunks):
        chunk_type = chunk.get("chunk_type", "")
        text = chunk.get("content", "") or chunk.get("text", "")
        chunk_index = chunk.get("chunk_index", i)
        if chunk_types is not None and chunk_type not in chunk_types:
            continue
        if _has_substantive_content(text):
            text, was_truncated = _truncate_oversized(text, MAX_EMBED_CHARS)
            if was_truncated:
                truncated_chunks += 1
                logger.warning(
                    "Chunk %d truncated from %d to %d chars (max_tokens=%d)",
                    chunk_index,
                    len(chunk.get("content", "") or chunk.get("text", "")),
                    len(text),
                    MAX_EMBED_TOKENS,
                )
            eligible.append((chunk_index, text))

    if chunk_types is not None:
        logger.info(
            "Embedding %d/%d chunks (types: %s)",
            len(eligible),
            total_chunks,
            ", ".join(sorted(chunk_types)),
        )
    else:
        logger.info("Embedding %d/%d chunks (all types)", len(eligible), total_chunks)

    embeddings: dict[str, list[float]] = {}

    if eligible:
        texts = [text for _, text in eligible]
        indices = [idx for idx, _ in eligible]

        retryer = Retrying(
            wait=wait_random_exponential(multiplier=1, max=120),
            stop=stop_after_delay(300),
            retry=retry_if_exception_type(TRANSIENT_ERRORS),
            before_sleep=_before_sleep(limiter),
            reraise=True,
        )

        for batch_start in range(0, len(texts), EMBED_BATCH_SIZE):
            batch_texts = texts[batch_start:batch_start + EMBED_BATCH_SIZE]
            batch_indices = indices[batch_start:batch_start + EMBED_BATCH_SIZE]

            vectors = retryer(_embed_batch, client, batch_texts, limiter=limiter)

            for idx, vector in zip(batch_indices, vectors):
                embeddings[str(idx)] = vector

    dims = len(next(iter(embeddings.values()))) if embeddings else 0

    return {
        "model": EMBEDDING_MODEL,
        "dims": dims,
        "embed_chunk_types": sorted(chunk_types) if chunk_types is not None else None,
        "total_chunks": total_chunks,
        "embedded_chunks": len(embeddings),
        "truncated_chunks": truncated_chunks,
        "embeddings": embeddings,
    }
