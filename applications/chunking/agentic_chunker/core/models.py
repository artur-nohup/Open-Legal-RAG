"""Pydantic models for hierarchical document chunking templates."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

from .config import ChunkType, PredefinedPattern


# --- Model factory for dynamic enum support ---


def build_models(chunk_type_enum=None, pattern_enum=None):
    """Build Pydantic model classes with the given enums.

    When custom chunk types or predefined patterns are needed (per-rule config),
    call this with extended enums from ``extend_enums()``.  Returns a tuple of
    ``(ChunkingTemplate, LineRange, RegexSplit, PredefinedSplit, ChunkRule)``.
    """
    ct = chunk_type_enum or ChunkType
    pp = pattern_enum or PredefinedPattern

    class _LineRange(BaseModel):
        method: Literal["line_range"] = "line_range"
        start: int = Field(..., description="First line number (inclusive)")
        end: Optional[int] = Field(
            None, description="Last line number (inclusive). Omit to select through the last line of the parent scope."
        )
        chunk_type: Optional[ct] = Field(
            None,
            description="Semantic type for this chunk (e.g., HEADER, FOOTER, BODY). Children inherit this type automatically.",
        )
        heading_lines: Optional[int] = Field(
            None,
            description="Number of leading lines to treat as heading text for breadcrumb computation (kept in chunk content). Omit when no heading extraction is needed.",
        )
        children: Optional[_ChunkRule | list[_LineRange | _RegexSplit | _PredefinedSplit]] = Field(
            None, description="Rule to further split this chunk into sub-chunks. Can be a single ChunkRule or a list of rules (like top-level chunks)."
        )

    class _RegexSplit(BaseModel):
        method: Literal["regex_split"] = "regex_split"
        pattern: str = Field(
            ...,
            description="Regex where each match marks the start of a new chunk. The text before the first match becomes the first chunk (if non-empty).",
        )
        chunk_type: Optional[ct] = Field(
            None,
            description="Semantic type for this chunk (e.g., HEADER, FOOTER, BODY). Children inherit this type automatically.",
        )
        heading_lines: Optional[int] = Field(
            None,
            description="Number of leading lines to treat as heading text for breadcrumb computation (kept in chunk content). Omit when no heading extraction is needed.",
        )
        children: Optional[_ChunkRule | list[_LineRange | _RegexSplit | _PredefinedSplit]] = Field(
            None, description="Rule applied recursively to each resulting sub-chunk. Can be a single ChunkRule or a list of rules."
        )

    class _PredefinedSplit(BaseModel):
        method: Literal["predefined_split"] = "predefined_split"
        pattern_name: pp = Field(
            ..., description="Name of predefined regex to use as split boundary"
        )
        chunk_type: Optional[ct] = Field(
            None,
            description="Semantic type for this chunk (e.g., HEADER, FOOTER, BODY). Children inherit this type automatically.",
        )
        heading_lines: Optional[int] = Field(
            None,
            description="Number of leading lines to treat as heading text for breadcrumb computation (kept in chunk content). Omit when no heading extraction is needed.",
        )
        children: Optional[_ChunkRule | list[_LineRange | _RegexSplit | _PredefinedSplit]] = Field(
            None, description="Rule applied recursively to each resulting sub-chunk. Can be a single ChunkRule or a list of rules."
        )

    class _ChunkRule(BaseModel):
        rule: _LineRange | _RegexSplit | _PredefinedSplit = Field(
            ...,
            description="The chunking method to apply. Choose one: line_range (explicit lines), regex_split (custom pattern), or predefined_split (built-in pattern).",
        )

    class _ChunkingTemplate(BaseModel):
        chunks: list[_LineRange | _RegexSplit | _PredefinedSplit] = Field(
            ...,
            description="Ordered list of top-level chunking rules. Each defines a document segment. Use children for nested sub-chunking.",
        )

    _LineRange.model_rebuild()
    _RegexSplit.model_rebuild()
    _PredefinedSplit.model_rebuild()
    _ChunkRule.model_rebuild()

    return _ChunkingTemplate, _LineRange, _RegexSplit, _PredefinedSplit, _ChunkRule


# --- Default model classes (built at import time with default enums) ---


class LineRange(BaseModel):
    """Select a chunk by line number(s). Lines are 1-indexed as annotated with [N]."""

    method: Literal["line_range"] = "line_range"
    start: int = Field(..., description="First line number (inclusive)")
    end: Optional[int] = Field(
        None, description="Last line number (inclusive). Omit to select through the last line of the parent scope."
    )
    chunk_type: Optional[ChunkType] = Field(
        None,
        description="Semantic type for this chunk (e.g., HEADER, FOOTER, BODY). Children inherit this type automatically.",
    )
    heading_lines: Optional[int] = Field(
        None,
        description="Number of leading lines to treat as heading text for breadcrumb computation (kept in chunk content). Omit when no heading extraction is needed.",
    )
    children: Optional[ChunkRule | list[LineRange | RegexSplit | PredefinedSplit]] = Field(
        None, description="Rule to further split this chunk into sub-chunks. Can be a single ChunkRule or a list of rules (like top-level chunks)."
    )


class RegexSplit(BaseModel):
    """Split into chunks using a regex. Each match starts a new chunk."""

    method: Literal["regex_split"] = "regex_split"
    pattern: str = Field(
        ...,
        description="Regex where each match marks the start of a new chunk. The text before the first match becomes the first chunk (if non-empty).",
    )
    chunk_type: Optional[ChunkType] = Field(
        None,
        description="Semantic type for this chunk (e.g., HEADER, FOOTER, BODY). Children inherit this type automatically.",
    )
    heading_lines: Optional[int] = Field(
        None,
        description="Number of leading lines to treat as heading text for breadcrumb computation (kept in chunk content). Omit when no heading extraction is needed.",
    )
    children: Optional[ChunkRule | list[LineRange | RegexSplit | PredefinedSplit]] = Field(
        None, description="Rule applied recursively to each resulting sub-chunk. Can be a single ChunkRule or a list of rules."
    )


class PredefinedSplit(BaseModel):
    """Split using a predefined regex pattern by name."""

    method: Literal["predefined_split"] = "predefined_split"
    pattern_name: PredefinedPattern = Field(
        ..., description="Name of predefined regex to use as split boundary"
    )
    chunk_type: Optional[ChunkType] = Field(
        None,
        description="Semantic type for this chunk (e.g., HEADER, FOOTER, BODY). Children inherit this type automatically.",
    )
    heading_lines: Optional[int] = Field(
        None,
        description="Number of leading lines to treat as heading text for breadcrumb computation (kept in chunk content). Omit when no heading extraction is needed.",
    )
    children: Optional[ChunkRule | list[LineRange | RegexSplit | PredefinedSplit]] = Field(
        None, description="Rule applied recursively to each resulting sub-chunk. Can be a single ChunkRule or a list of rules."
    )


# --- Recursive chunk rule (union of methods) ---


class ChunkRule(BaseModel):
    """A single chunking rule. Pick exactly one method to define how to split."""

    rule: LineRange | RegexSplit | PredefinedSplit = Field(
        ...,
        description="The chunking method to apply. Choose one: line_range (explicit lines), regex_split (custom pattern), or predefined_split (built-in pattern).",
    )


# --- Top-level template ---


class ChunkingTemplate(BaseModel):
    """Root template defining how to hierarchically chunk a document."""

    chunks: list[LineRange | RegexSplit | PredefinedSplit] = Field(
        ...,
        description="Ordered list of top-level chunking rules. Each defines a document segment. Use children for nested sub-chunking.",
    )


# Rebuild models to resolve forward references
LineRange.model_rebuild()
RegexSplit.model_rebuild()
PredefinedSplit.model_rebuild()
ChunkRule.model_rebuild()
