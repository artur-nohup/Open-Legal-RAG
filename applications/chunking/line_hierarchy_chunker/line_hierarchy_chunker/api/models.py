"""API models aligned with the original agentic chunker."""

from __future__ import annotations

from typing import Dict, List, Literal, Optional

from pydantic import BaseModel


class SkillInputData(BaseModel):
    """Input data sent by Azure AI Search for each record."""

    text: str
    template: Optional[dict] = None


class SkillRequestRecord(BaseModel):
    """A single record inside the values array of the skill request."""

    recordId: str
    data: SkillInputData


class SkillRequest(BaseModel):
    """Top-level skill request."""

    values: List[SkillRequestRecord]


class ChunkOutput(BaseModel):
    """Leaf chunk returned by the service."""

    content: str
    start_line: int
    end_line: int
    depth: int
    hierarchy_path: str
    rule_type: Optional[str] = None
    pattern_used: Optional[str] = None
    chunk_type: Optional[str] = None

    start_char: Optional[int] = None
    end_char: Optional[int] = None
    span_type: Optional[Literal["line", "fragment"]] = None
    label: Optional[str] = None
    token_estimate: Optional[int] = None


class SkillResponseData(BaseModel):
    """Output data returned for one skill record."""

    chunks: List[ChunkOutput] = []
    doc_id: Optional[str] = None
    total_chunks: int = 0
    template: Optional[dict] = None


class SkillError(BaseModel):
    """Error attached to a single response record."""

    message: str


class SkillWarning(BaseModel):
    """Warning attached to a single response record."""

    message: str


class SkillResponseRecord(BaseModel):
    """One record inside the skill response envelope."""

    recordId: str
    data: SkillResponseData
    errors: Optional[List[SkillError]] = None
    warnings: Optional[List[SkillWarning]] = None


class SkillResponse(BaseModel):
    """Top-level skill response."""

    values: List[SkillResponseRecord]


class HealthResponse(BaseModel):
    """Simple health response."""

    status: str = "ok"
    provider: str
    model_name: str
    split_threshold_tokens: int
    max_depth: int
    discovery_parallelism: int


class ProcessRequest(BaseModel):
    """Manual chunking request."""

    text: str
    template: Optional[dict] = None
    config: Optional[Dict] = None


class NodeOutput(BaseModel):
    """Flat debug node metadata."""

    start_line: int
    end_line: int
    start_char: int
    end_char: int
    depth: int
    hierarchy_path: str
    span_type: Literal["line", "fragment"]
    creation_method: str
    level_name: Optional[str] = None
    label: Optional[str] = None
    pattern_family: Optional[str] = None
    chunk_type: Optional[str] = None
    token_estimate: int
    child_count: int
    is_leaf: bool


class StatsOutput(BaseModel):
    """Counters describing one run."""

    line_level_calls: int
    fragment_calls: int


class ProcessResult(BaseModel):
    """Drop-in process result with extra debug fields."""

    chunks: List[ChunkOutput]
    template: dict
    chunk_count: int
    nodes: List[NodeOutput] = []
    stats: Optional[StatsOutput] = None


class JobResponse(BaseModel):
    """Response for sync and async processing."""

    job_id: str
    status: Literal["processing", "completed", "failed"]
    result: Optional[ProcessResult] = None
    error: Optional[str] = None
    created_at: str
    completed_at: Optional[str] = None
