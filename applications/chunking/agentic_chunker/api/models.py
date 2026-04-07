from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


# ---------------------------------------------------------------------------
# Azure AI Search Custom Web API Skill — Request Schema
# https://learn.microsoft.com/en-us/azure/search/cognitive-search-custom-skill-interface
# ---------------------------------------------------------------------------


class SkillInputData(BaseModel):
    """Input data sent by Azure AI Search for each record.

    The ``text`` field maps to the skill's ``inputs[].name = "text"``
    definition in the skillset.  An optional ``template`` dict allows
    callers to bypass LLM-based template generation.
    """

    text: str
    template: dict | None = None


class SkillRequestRecord(BaseModel):
    """A single record inside the ``values`` array of the skill request."""

    recordId: str
    data: SkillInputData


class SkillRequest(BaseModel):
    """Top-level request envelope sent by Azure AI Search."""

    values: list[SkillRequestRecord]


# ---------------------------------------------------------------------------
# Azure AI Search Custom Web API Skill — Response Schema
# ---------------------------------------------------------------------------


class ChunkOutput(BaseModel):
    """A single chunk produced by the chunking service.

    Returned as an element of the ``chunks`` array inside ``data``.
    Index projections with ``sourceContext: "/document/pages/*"``
    expand each element into a separate search index document.
    """

    content: str
    start_line: int
    end_line: int
    depth: int
    hierarchy_path: str
    rule_type: str | None = None
    pattern_used: str | None = None
    chunk_type: str | None = None
    breadcrumb: list[str] = []
    heading_line_count: int = 0


class SkillResponseData(BaseModel):
    """Output data returned for each processed record.

    The ``chunks`` array is the primary output consumed by index
    projections.  Extra metadata (``doc_id``, ``total_chunks``,
    ``template``) is available for debugging / downstream skills.
    """

    chunks: list[ChunkOutput] = []
    doc_id: str | None = None
    total_chunks: int = 0
    template: dict | None = None


class SkillError(BaseModel):
    """Error message attached to a single response record."""

    message: str


class SkillWarning(BaseModel):
    """Warning message attached to a single response record."""

    message: str


class SkillResponseRecord(BaseModel):
    """A single record inside the ``values`` array of the skill response.

    ``recordId`` **must** match the corresponding request record.
    ``errors`` and ``warnings`` are required fields but may be ``None``
    or empty lists.
    """

    recordId: str
    data: SkillResponseData
    errors: list[SkillError] | None = None
    warnings: list[SkillWarning] | None = None


class SkillResponse(BaseModel):
    """Top-level response envelope returned to Azure AI Search.

    Must contain exactly one record per input record, matched by
    ``recordId``.
    """

    values: list[SkillResponseRecord]


# ---------------------------------------------------------------------------
# Internal / management models (not part of the Azure skill interface)
# ---------------------------------------------------------------------------


class DocumentSummary(BaseModel):
    """Summary model for a stored document."""

    doc_id: str
    created: str


class DocumentDetail(BaseModel):
    """Detailed model for a stored document."""

    doc_id: str
    original_text: str
    template: dict
    chunks: list[ChunkOutput]
    total_chunks: int
    input_tokens: int | None = None
    output_tokens: int | None = None


class HealthResponse(BaseModel):
    """Response model for health check endpoint."""

    status: str = "ok"
    total_documents: int
    learned_patterns: int
    queue_depth: int = 0
    queue_workers: int = 0
    queue_max_size: int = 0


# ---------------------------------------------------------------------------
# Manual processing API models
# ---------------------------------------------------------------------------


class ProcessRequest(BaseModel):
    """Manual chunking request. Provide text + either a template or config."""

    text: str
    template: dict | None = None
    config: dict | None = None


class ProcessResult(BaseModel):
    """Result of manual chunking."""

    chunks: list[ChunkOutput]
    template: dict
    chunk_count: int


class JobResponse(BaseModel):
    """Response for both sync and async processing."""

    job_id: str
    status: Literal["processing", "completed", "failed"]
    result: ProcessResult | None = None
    error: str | None = None
    created_at: str
    completed_at: str | None = None
