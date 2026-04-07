"""LLM integration: client, prompt builder, and regex learning."""

from .client import ChunkingClient, GenerationResult, RechunkContext
from .prompt_builder import annotate_document, build_rechunk_prompt, build_system_prompt
from .regex_registry import RegexEquivalenceGroup, RegexRegistry

__all__ = [
    "ChunkingClient",
    "GenerationResult",
    "RechunkContext",
    "annotate_document",
    "build_rechunk_prompt",
    "build_system_prompt",
    "RegexEquivalenceGroup",
    "RegexRegistry",
]
