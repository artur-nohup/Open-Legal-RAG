"""Chunking orchestration -- wraps the agentic_chunker core executor."""

import dataclasses
import logging
import os
from typing import Any

from agentic_chunker.core import ChunkingExecutor, ChunkingTemplate
from agentic_chunker.core.content_quality import has_substantive_content
from agentic_chunker.core.models import RegexSplit
from agentic_chunker.llm.provider_settings import (
    resolve_provider_settings,
    resolve_rechunk_provider_settings,
)

logger = logging.getLogger(__name__)

# Default fixed-mode template: split every N lines
FIXED_CHUNK_LINES = int(os.environ.get("FIXED_CHUNK_LINES", "30"))


def _materialize_chunks(chunks: list[Any]) -> list[dict[str, Any]]:
    """Convert executor output to persisted leaf-chunk dicts.

    The worker should persist only leaf chunks so heading parents remain
    structural context and their body chunks are what downstream steps read.
    """
    chunk_dicts: list[dict[str, Any]] = []

    def _walk(nodes: list[Any], inherited_chunk_type: str | None = None) -> None:
        for chunk in nodes:
            effective_chunk_type = getattr(chunk, "chunk_type", None) or inherited_chunk_type
            children = getattr(chunk, "children", None) or []

            if children:
                _walk(children, effective_chunk_type)
                continue

            payload = dataclasses.asdict(chunk)
            payload["chunk_type"] = effective_chunk_type

            if not has_substantive_content(payload.get("content")):
                continue

            payload["chunk_index"] = len(chunk_dicts)
            chunk_dicts.append(payload)

    _walk(chunks)
    return chunk_dicts


def _fixed_chunk(text: str, chunk_lines: int | None = None) -> dict:
    """Simple fixed-size chunking: split text into chunks of N lines."""
    n = chunk_lines or FIXED_CHUNK_LINES
    lines = text.split("\n")
    chunks = []
    for i in range(0, len(lines), n):
        sl = lines[i : i + n]
        chunks.append({
            "chunk_index": len(chunks),
            "content": "\n".join(sl),
            "start_line": i + 1,
            "end_line": min(i + n, len(lines)),
            "depth": 0,
            "hierarchy_path": str(len(chunks)),
            "rule_type": "fixed_split",
            "pattern_used": f"every {n} lines",
            "chunk_type": "BODY",
        })

    return {
        "chunks": chunks,
        "template": None,
        "chunk_count": len(chunks),
        "chunking_mode": "fixed",
    }


def chunk_document(text: str, limiter=None, config: dict | None = None, doc_id: str | None = None) -> dict[str, Any]:
    """Chunk a document using the configured mode.

    Args:
        text: The document text to chunk.
        limiter: Optional AdaptiveRateLimiter instance for pacing LLM calls.
        config: Optional per-rule chunking config from pipeline_rule_steps.step_config.
        doc_id: Optional document identifier for debug tracing.

    Returns a dict written to chunking_runs + chunking_outputs tables.
    """
    # Per-rule mode override, falling back to environment variable
    chunking_mode = (config or {}).get("chunking_mode") or os.environ.get("CHUNKING_MODE", "fixed")

    if chunking_mode == "fixed":
        fixed_lines = (config or {}).get("fixed_chunk_lines")
        return _fixed_chunk(text, chunk_lines=fixed_lines)

    elif chunking_mode == "llm":
        # LLM mode: use the ChunkingClient to generate a template, then execute it
        # Import here to avoid loading OpenAI SDK when in fixed mode
        import asyncio

        from agentic_chunker.core.config import build_merged_pattern_registry
        from agentic_chunker.core.rechunker import _SKIP_TYPES, rechunk_oversized
        from agentic_chunker.llm import ChunkingClient
        from agentic_chunker.storage.debug_trace import create_tracer
        from agentic_chunker.storage.settings import Settings

        resolution = resolve_provider_settings(config)
        settings = resolution.settings
        tracer = create_tracer(doc_id or "unknown", debug_dir=settings.CHUNKING_DEBUG_DIR)
        provider = resolution.provider

        logger.info("LLM provider=%s model=%s", provider, settings.MODEL_NAME)

        client = ChunkingClient(settings=settings, provider=provider)

        # Rate limit before LLM call — skip for external providers
        # that don't send x-ratelimit-* headers.
        if limiter and not resolution.skip_rate_limit:
            from rate_limiter import estimate_tokens

            estimated = estimate_tokens(text, completion_estimate=2000)
            limiter.acquire(estimated)

        # Build merged pattern registry if custom presets are provided
        custom_presets = (config or {}).get("custom_presets")
        pattern_registry = build_merged_pattern_registry(custom_presets) if custom_presets else None

        # Run async generate in a sync context
        loop = asyncio.new_event_loop()
        if tracer.enabled:
            tracer.write_input(text)
        try:
            result = loop.run_until_complete(
                client.generate(text, chunking_config=config, tracer=tracer)
            )

            if result.error or result.template is None:
                raise RuntimeError(f"LLM chunking failed: {result.error}")

            final_template = result.template
            if tracer.enabled:
                tracer.write_template("initial", final_template.model_dump())

            executor = ChunkingExecutor(final_template, pattern_registry=pattern_registry)
            chunks = executor.execute(text)

            if tracer.enabled:
                tracer.write_chunks("after_execute", [dataclasses.asdict(c) for c in chunks])

            if settings.RECHUNK_ENABLED:
                rechunk_resolution = resolve_rechunk_provider_settings(
                    config,
                    default_resolution=resolution,
                )
                rechunk_client = client
                if rechunk_resolution != resolution:
                    rechunk_client = ChunkingClient(
                        settings=rechunk_resolution.settings,
                        provider=rechunk_resolution.provider,
                    )

                rechunk_skip = (config or {}).get("rechunk_skip_types")
                skip_types = _SKIP_TYPES | set(rechunk_skip or [])

                try:
                    refined = loop.run_until_complete(
                        rechunk_oversized(
                            text,
                            final_template,
                            rechunk_client,
                            chunking_config=config,
                            regex_registry=None,
                            pattern_registry=pattern_registry,
                            max_chars=int((config or {}).get("rechunk_max_chunk_chars", settings.RECHUNK_MAX_CHUNK_CHARS)),
                            skip_types=skip_types,
                            max_depth=int((config or {}).get("rechunk_max_depth", settings.RECHUNK_MAX_DEPTH)),
                            validation_retries=int((config or {}).get("rechunk_validation_retries", settings.RECHUNK_VALIDATION_RETRIES)),
                            parallelism=int((config or {}).get("rechunk_parallelism", settings.RECHUNK_PARALLELISM)),
                            tracer=tracer,
                        )
                    )
                    final_template = refined.template
                    chunks = refined.chunks
                finally:
                    if rechunk_client is not client:
                        loop.run_until_complete(rechunk_client.close())
        finally:
            loop.run_until_complete(client.close())
            loop.close()

        # Add chunk_index to each chunk dict so downstream workers
        # (embedding, indexing) can correlate chunks with their embeddings.
        chunk_dicts = _materialize_chunks(chunks)

        if tracer.enabled:
            tracer.write_final(final_template.model_dump(), chunk_dicts)

        return {
            "chunks": chunk_dicts,
            "template": final_template.model_dump(),
            "chunk_count": len(chunk_dicts),
            "chunking_mode": "llm",
        }

    else:
        raise ValueError(f"Unknown chunking mode: {chunking_mode}")
