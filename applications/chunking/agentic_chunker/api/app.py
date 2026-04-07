from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import sentry_sdk
from fastapi import FastAPI, HTTPException, Query, Security
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from fastapi.security import APIKeyHeader
from resource_metrics import start_resource_metrics
from sentry_config import init_sentry

from ..core.config import build_merged_pattern_registry, extend_enums
from ..core.executor import Chunk, ChunkingExecutor
from ..core.models import ChunkingTemplate, LineRange, build_models
from ..core.rechunker import _SKIP_TYPES, rechunk_oversized
from ..llm.client import ChunkingClient
from ..llm.provider_settings import resolve_provider_settings, resolve_rechunk_provider_settings
from ..llm.regex_registry import RegexRegistry
from ..storage.persistence import (
    generate_doc_id,
    list_documents,
    load_document,
    save_document,
)
from ..storage.settings import settings
from .models import (
    ChunkOutput,
    DocumentDetail,
    DocumentSummary,
    HealthResponse,
    JobResponse,
    ProcessRequest,
    ProcessResult,
    SkillError,
    SkillRequest,
    SkillResponse,
    SkillResponseData,
    SkillResponseRecord,
)
from .queue import QueueFullError, WorkQueue

logger = logging.getLogger(__name__)
logging.getLogger("openai").setLevel(logging.WARNING)
logging.getLogger("httpx").setLevel(logging.WARNING)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _chunks_to_output(chunks: list[Chunk]) -> list[ChunkOutput]:
    """Flatten executor Chunk tree into a flat list of ChunkOutput models.

    Returns ALL chunks (parents + children) in depth-first order.
    Used by the ``/documents/{doc_id}`` API endpoint and other internal
    consumers that need the full set.
    """
    result: list[ChunkOutput] = []
    for chunk in chunks:
        result.append(
            ChunkOutput(
                content=chunk.content,
                start_line=chunk.start_line,
                end_line=chunk.end_line,
                depth=chunk.depth,
                hierarchy_path=chunk.hierarchy_path,
                rule_type=chunk.rule_type,
                pattern_used=chunk.pattern_used,
                chunk_type=chunk.chunk_type,
                breadcrumb=chunk.breadcrumb,
                heading_line_count=chunk.heading_line_count,
            )
        )
        if chunk.children:
            result.extend(_chunks_to_output(chunk.children))
    return result


def _chunks_to_leaf_output(chunks: list[Chunk]) -> list[ChunkOutput]:
    """Flatten executor Chunk tree into a list of **leaf-only** ChunkOutput models.

    A leaf chunk is one that has no children.  ``chunk_type`` is inherited
    from the nearest ancestor that has one set, unless the leaf itself
    already has a chunk_type.

    Positional metadata (``start_line``, ``end_line``, ``depth``,
    ``hierarchy_path``) and original ``content`` are preserved.
    ``rule_type`` and ``pattern_used`` are omitted from the skill
    response (kept in the internal stored tree for debugging).
    """
    result: list[ChunkOutput] = []

    def _walk(
        node_list: list[Chunk],
        inherited_chunk_type: str | None,
    ) -> None:
        for chunk in node_list:
            effective_type = chunk.chunk_type if chunk.chunk_type else inherited_chunk_type

            if not chunk.children:
                result.append(
                    ChunkOutput(
                        content=chunk.content,
                        start_line=chunk.start_line,
                        end_line=chunk.end_line,
                        depth=chunk.depth,
                        hierarchy_path=chunk.hierarchy_path,
                        chunk_type=effective_type,
                        breadcrumb=chunk.breadcrumb,
                        heading_line_count=chunk.heading_line_count,
                    )
                )
            else:
                _walk(chunk.children, effective_type)

    _walk(chunks, None)
    return result


def _collect_regex_patterns(chunks: list[Chunk]) -> list[str]:
    """Walk chunks and collect ``pattern_used`` where ``rule_type == 'regex_split'``."""
    patterns: list[str] = []
    for chunk in chunks:
        if chunk.rule_type == "regex_split" and chunk.pattern_used:
            patterns.append(chunk.pattern_used)
        if chunk.children:
            patterns.extend(_collect_regex_patterns(chunk.children))
    return patterns


def _generate_fixed_template(text: str, lines_per_chunk: int) -> ChunkingTemplate:
    """Generate a simple fixed-size template that splits by line count.

    Bypasses the LLM entirely — useful for cost-free testing.
    """
    total_lines = len(text.split("\n"))
    rules: list[LineRange] = []
    for start in range(1, total_lines + 1, lines_per_chunk):
        end = min(start + lines_per_chunk - 1, total_lines)
        rules.append(LineRange(start=start, end=end, chunk_type="REST"))
    return ChunkingTemplate(chunks=rules)


async def _process_record(
    text: str,
    template_dict: dict | None,
    client: ChunkingClient,
    registry: RegexRegistry,
    data_dir: Path,
) -> SkillResponseData:
    """Process a single record and return the response data.

    If ``template_dict`` is provided it is used directly; otherwise the
    LLM generates a template.

    Raises on fatal errors so the caller can catch and build a proper
    error response record.
    """
    input_tokens = None
    output_tokens = None

    if template_dict is not None:
        template = ChunkingTemplate.model_validate(template_dict)
    elif settings.CHUNKING_MODE == "fixed":
        template = _generate_fixed_template(text, settings.FIXED_CHUNK_LINES)
        logger.info("Using fixed chunking (%d lines/chunk)", settings.FIXED_CHUNK_LINES)
    else:
        learned_presets = registry.get_learned_presets()
        generation_result = await client.generate(text, learned_presets)

        if generation_result.error:
            raise RuntimeError(generation_result.error)

        template = generation_result.template
        input_tokens = generation_result.input_tokens
        output_tokens = generation_result.output_tokens

    executor = ChunkingExecutor(template, regex_registry=registry)
    chunks = executor.execute(text)

    # Record any custom regex patterns used
    regex_patterns = _collect_regex_patterns(chunks)
    if regex_patterns:
        registry.record_patterns(regex_patterns)

    # Persist to disk
    doc_id = generate_doc_id()
    save_document(
        data_dir,
        doc_id,
        text,
        template,
        chunks,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )

    # Skill response: leaf-only chunks with breadcrumb context
    chunk_outputs = _chunks_to_leaf_output(chunks)

    return SkillResponseData(
        chunks=chunk_outputs,
        doc_id=doc_id,
        total_chunks=len(chunk_outputs),
        template=template.model_dump(),
    )


# ---------------------------------------------------------------------------
# Lifespan
# ---------------------------------------------------------------------------


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Lifespan context manager for startup and shutdown."""
    data_dir = settings.DATA_DIR
    data_dir.mkdir(parents=True, exist_ok=True)

    registry = RegexRegistry(
        persistence_path=data_dir / "regex_registry.json",
        promotion_threshold=settings.REGEX_PROMOTION_THRESHOLD,
        top_n=settings.REGEX_TOP_N,
    )

    startup_settings = settings.model_copy(
        update={
            "AZURE_OPENAI_ENDPOINT": None,
            "OPENAI_API_BASE": None,
        }
    )
    client = ChunkingClient(settings=startup_settings, provider="openai")

    queue = WorkQueue(
        num_workers=settings.QUEUE_WORKERS,
        max_size=settings.QUEUE_MAX_SIZE,
        item_ttl_seconds=settings.effective_queue_item_ttl,
    )
    await queue.start()

    app.state.data_dir = data_dir
    app.state.registry = registry
    app.state.client = client
    app.state.queue = queue
    app.state.jobs = {}

    if settings.ENABLE_WEB_UI:
        from .web_ui import router as web_ui_router

        app.include_router(web_ui_router)

    stop_metrics = start_resource_metrics("agentic-chunker")

    yield

    await queue.stop()
    await client.close()
    stop_metrics()
    sentry_sdk.flush(timeout=2.0)


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

init_sentry("agentic-chunker")

app = FastAPI(lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.get("/")
async def root_redirect():
    """Redirect root to the web UI."""
    return RedirectResponse(url="/ui")


# ---------------------------------------------------------------------------
# Chunking skill endpoint
# ---------------------------------------------------------------------------


@app.post("/api/chunk", response_model=SkillResponse)
async def chunk_skill(request: SkillRequest) -> SkillResponse:
    """Chunking skill endpoint.

    Accepts a skill request envelope, processes each record (generating a
    chunking template via LLM when none is provided), and returns the
    skill response envelope.

    Records are submitted to the internal work queue for concurrency
    control and backpressure.
    """
    sentry_sdk.metrics.distribution(
        "chunker.batch_size", len(request.values), attributes={"service": "agentic-chunker"},
    )

    queue: WorkQueue = app.state.queue

    async def _handle_record(record) -> SkillResponseRecord:
        try:
            future = queue.submit(
                lambda r=record: _process_record(
                    text=r.data.text,
                    template_dict=r.data.template,
                    client=app.state.client,
                    registry=app.state.registry,
                    data_dir=app.state.data_dir,
                )
            )
            data = await future
            return SkillResponseRecord(
                recordId=record.recordId,
                data=data,
                errors=None,
                warnings=None,
            )
        except QueueFullError:
            raise HTTPException(
                status_code=503,
                detail="Service temporarily overloaded. Try again later.",
            )
        except asyncio.TimeoutError:
            logger.warning("Record %s timed out", record.recordId)
            return SkillResponseRecord(
                recordId=record.recordId,
                data=SkillResponseData(),
                errors=[SkillError(message="Processing timed out")],
                warnings=None,
            )
        except Exception as exc:
            logger.exception("Error processing record %s", record.recordId)
            return SkillResponseRecord(
                recordId=record.recordId,
                data=SkillResponseData(),
                errors=[SkillError(message=str(exc))],
                warnings=None,
            )

    response_records = await asyncio.gather(
        *[_handle_record(record) for record in request.values]
    )

    error_count = sum(1 for r in response_records if r.errors)
    if error_count:
        sentry_sdk.metrics.count(
            "chunker.record_errors", error_count, attributes={"service": "agentic-chunker"},
        )

    return SkillResponse(values=list(response_records))


# ---------------------------------------------------------------------------
# Internal / management endpoints
# ---------------------------------------------------------------------------


@app.get("/health", response_model=HealthResponse)
async def health_check() -> HealthResponse:
    """Check API health status."""
    documents = list_documents(app.state.data_dir)
    learned_presets = app.state.registry.get_learned_presets()
    queue: WorkQueue = app.state.queue

    return HealthResponse(
        status="healthy",
        total_documents=len(documents),
        learned_patterns=len(learned_presets),
        queue_depth=queue.depth,
        queue_workers=queue.num_workers,
        queue_max_size=queue.max_size,
    )


@app.get("/documents", response_model=list[DocumentSummary])
async def get_documents() -> list[DocumentSummary]:
    """List all processed documents."""
    return list_documents(app.state.data_dir)


@app.get("/documents/{doc_id}", response_model=DocumentDetail)
async def get_document(doc_id: str) -> DocumentDetail:
    """Get details of a specific document."""
    try:
        return load_document(app.state.data_dir, doc_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"Document {doc_id} not found")


@app.get("/samples", response_model=list[str])
async def list_samples() -> list[str]:
    """List all available sample files."""
    samples_dir = Path(__file__).parent.parent / "data" / "samples"
    if not samples_dir.exists():
        return []

    return sorted(
        [
            f.name
            for f in samples_dir.glob("*.txt")
            if f.name != "_manifest.json.txt"
        ]
    )


# ---------------------------------------------------------------------------
# Manual processing API
# ---------------------------------------------------------------------------

api_key_header = APIKeyHeader(name="X-API-Key")


async def verify_api_key(api_key: str = Security(api_key_header)):
    """Validate the X-API-Key header against the configured PROCESS_API_KEY."""
    if not settings.PROCESS_API_KEY:
        raise HTTPException(status_code=500, detail="PROCESS_API_KEY not configured")
    if api_key != settings.PROCESS_API_KEY:
        raise HTTPException(status_code=401, detail="Invalid API key")


def _execute_chunking(
    text: str,
    request: ProcessRequest,
) -> ProcessResult:
    """Run chunking synchronously and return a ProcessResult.

    If ``request.template`` is provided, execute directly.
    If ``request.config`` specifies ``chunking_mode == "fixed"``, use fixed chunking.
    Otherwise, this raises because LLM generation requires ``await``.
    """
    config = request.config or {}
    custom_chunk_types = config.get("custom_chunk_types")
    custom_presets = config.get("custom_presets")
    pattern_registry = build_merged_pattern_registry(custom_presets) if custom_presets else None

    # Build the template model class -- use extended enums when custom
    # types/presets are provided so that custom pattern_name values are valid.
    template_cls = ChunkingTemplate
    if custom_chunk_types or custom_presets:
        ct_enum, pp_enum = extend_enums(custom_chunk_types, custom_presets)
        template_cls, *_ = build_models(ct_enum, pp_enum)

    if request.template is not None:
        template = template_cls.model_validate(request.template)
        executor = ChunkingExecutor(
            template,
            regex_registry=app.state.registry,
            pattern_registry=pattern_registry,
        )
        chunks = executor.execute(text)
        chunk_outputs = _chunks_to_leaf_output(chunks)
        return ProcessResult(
            chunks=chunk_outputs,
            template=template.model_dump(),
            chunk_count=len(chunk_outputs),
        )

    if config.get("chunking_mode") == "fixed":
        lines_per_chunk = config.get("fixed_chunk_lines", settings.FIXED_CHUNK_LINES)
        template = _generate_fixed_template(text, lines_per_chunk)
        executor = ChunkingExecutor(
            template,
            regex_registry=app.state.registry,
            pattern_registry=pattern_registry,
        )
        chunks = executor.execute(text)
        chunk_outputs = _chunks_to_leaf_output(chunks)
        return ProcessResult(
            chunks=chunk_outputs,
            template=template.model_dump(),
            chunk_count=len(chunk_outputs),
        )

    # LLM-based generation
    raise ValueError("LLM generation required but not handled in sync helper")


async def _execute_chunking_async(
    text: str,
    request: ProcessRequest,
) -> ProcessResult:
    """Run chunking, using LLM generation if no template is provided."""
    config = request.config or {}

    # Template provided or fixed mode -- no LLM needed
    if request.template is not None or config.get("chunking_mode") == "fixed":
        return _execute_chunking(text, request)

    # LLM generation path
    from ..storage.debug_trace import create_tracer
    registry: RegexRegistry = app.state.registry
    custom_presets = config.get("custom_presets")
    pattern_registry = build_merged_pattern_registry(custom_presets) if custom_presets else None
    resolution = resolve_provider_settings(config)
    tracer = create_tracer("api", debug_dir=resolution.settings.CHUNKING_DEBUG_DIR)
    if tracer.enabled:
        tracer.write_input(text)
    client = ChunkingClient(settings=resolution.settings, provider=resolution.provider)
    try:
        generation_result = await client.generate(
            text,
            learned_presets=registry.get_learned_presets(),
            chunking_config=config if config else None,
            tracer=tracer,
        )
        if generation_result.error or generation_result.template is None:
            raise RuntimeError(f"LLM chunking failed: {generation_result.error}")

        template = generation_result.template
        executor = ChunkingExecutor(
            template,
            regex_registry=registry,
            pattern_registry=pattern_registry,
        )
        chunks = executor.execute(text)

        if tracer.enabled:
            tracer.write_chunks("post_executor", [
                {"chunk_type": c.chunk_type, "start_line": c.start_line, "end_line": c.end_line,
                 "depth": c.depth, "hierarchy_path": c.hierarchy_path,
                 "content": c.content, "rule_type": c.rule_type, "pattern_used": c.pattern_used}
                for c in _chunks_to_output(chunks)
            ])

        if resolution.settings.RECHUNK_ENABLED:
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
            try:
                refined = await rechunk_oversized(
                    text,
                    template,
                    rechunk_client,
                    learned_presets=registry.get_learned_presets(),
                    chunking_config=config if config else None,
                    regex_registry=registry,
                    pattern_registry=pattern_registry,
                    max_chars=int(config.get("rechunk_max_chunk_chars", resolution.settings.RECHUNK_MAX_CHUNK_CHARS)),
                    skip_types=_SKIP_TYPES | set(config.get("rechunk_skip_types") or []),
                    max_depth=int(config.get("rechunk_max_depth", resolution.settings.RECHUNK_MAX_DEPTH)),
                    validation_retries=int(config.get("rechunk_validation_retries", resolution.settings.RECHUNK_VALIDATION_RETRIES)),
                    parallelism=int(config.get("rechunk_parallelism", resolution.settings.RECHUNK_PARALLELISM)),
                    tracer=tracer,
                )
                template = refined.template
                chunks = refined.chunks
            finally:
                if rechunk_client is not client:
                    await rechunk_client.close()

        chunk_outputs = _chunks_to_leaf_output(chunks)

        if tracer.enabled:
            tracer.write_final(
                template.model_dump(),
                [{"chunk_type": c.chunk_type, "start_line": c.start_line, "end_line": c.end_line,
                  "depth": c.depth, "hierarchy_path": c.hierarchy_path, "content": c.content}
                 for c in chunk_outputs],
            )

        return ProcessResult(
            chunks=chunk_outputs,
            template=template.model_dump(),
            chunk_count=len(chunk_outputs),
        )
    finally:
        await client.close()


@app.post("/api/process", response_model=JobResponse)
async def process_document(
    request: ProcessRequest,
    mode: str = Query("sync", pattern="^(sync|async)$"),
    _api_key: None = Security(verify_api_key),
) -> JobResponse:
    """Manual chunking endpoint.

    Accepts text + optional template or config.  Use ``mode=sync`` (default)
    for immediate results or ``mode=async`` to get a job_id for polling.
    """
    job_id = uuid4().hex[:12]
    now = datetime.now(timezone.utc).isoformat()

    if mode == "sync":
        try:
            result = await _execute_chunking_async(request.text, request)
            return JobResponse(
                job_id=job_id,
                status="completed",
                result=result,
                created_at=now,
                completed_at=datetime.now(timezone.utc).isoformat(),
            )
        except Exception as exc:
            logger.exception("Process endpoint sync error")
            return JobResponse(
                job_id=job_id,
                status="failed",
                error=str(exc),
                created_at=now,
                completed_at=datetime.now(timezone.utc).isoformat(),
            )

    # Async mode -- return immediately, process in background
    job = JobResponse(
        job_id=job_id,
        status="processing",
        created_at=now,
    )
    app.state.jobs[job_id] = job

    async def _background_process():
        try:
            result = await _execute_chunking_async(request.text, request)
            job.status = "completed"
            job.result = result
            job.completed_at = datetime.now(timezone.utc).isoformat()
        except Exception as exc:
            logger.exception("Process endpoint async error for job %s", job_id)
            job.status = "failed"
            job.error = str(exc)
            job.completed_at = datetime.now(timezone.utc).isoformat()

    asyncio.create_task(_background_process())
    return job


@app.get("/api/jobs/{job_id}", response_model=JobResponse)
async def get_job(
    job_id: str,
    _api_key: None = Security(verify_api_key),
) -> JobResponse:
    """Poll for the status of an async processing job."""
    job = app.state.jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found")
    return job


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=settings.API_HOST, port=settings.API_PORT)
