"""Core chunking components: config, models, and executor."""

from .config import PATTERN_REGISTRY, PROMPT, PredefinedPattern, get_regex
from .content_quality import has_substantive_content, substantive_char_count
from .models import (
    ChunkingTemplate,
    ChunkRule,
    LineRange,
    PredefinedSplit,
    RegexSplit,
)
from .executor import Chunk, ChunkingExecutor

__all__ = [
    "PATTERN_REGISTRY",
    "PROMPT",
    "PredefinedPattern",
    "get_regex",
    "ChunkingTemplate",
    "ChunkRule",
    "LineRange",
    "PredefinedSplit",
    "RegexSplit",
    "Chunk",
    "ChunkingExecutor",
    "has_substantive_content",
    "substantive_char_count",
]
