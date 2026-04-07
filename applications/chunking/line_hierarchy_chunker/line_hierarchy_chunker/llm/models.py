"""Structured output models used by the LLM calls."""

from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field


class ScopeSegment(BaseModel):
    """One child segment inside the current scope."""

    start_line: int = Field(..., description="Local start line inside the current scope, inclusive")
    end_line: int = Field(..., description="Local end line inside the current scope, inclusive")
    label: Optional[str] = Field(None, description="Short label for the segment when obvious")
    pattern_family: Optional[str] = Field(
        None,
        description="Short pattern family such as numbered, decimal, lettered, roman, heading, or paragraph",
    )
    chunk_type: Optional[str] = Field(
        None,
        description="Semantic chunk type for this segment when it differs from the inherited type",
    )


class NextLevelResponse(BaseModel):
    """Structured result for next-level line-based segmentation."""

    should_split: bool = Field(..., description="True when this scope should be split at the next hierarchy level")
    level_name: Optional[str] = Field(
        None,
        description="Short name of the detected level, for example section, subsection, item, or paragraph",
    )
    segments: List[ScopeSegment] = Field(
        default_factory=list,
        description="Ordered child segments that cover the full current scope",
    )


class FragmentBoundaryResponse(BaseModel):
    """Structured result for single-line fragment splitting."""

    should_split: bool = Field(..., description="True when the current line should be split into smaller fragments")
    boundaries: List[str] = Field(
        default_factory=list,
        description="Exact text boundaries copied from the line. Each one starts a new fragment.",
    )
