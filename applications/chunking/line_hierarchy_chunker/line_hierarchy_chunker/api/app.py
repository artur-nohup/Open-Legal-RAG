"""FastAPI app for the line hierarchy chunker."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import re
from typing import Dict, Optional, Tuple
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Query, Security
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import APIKeyHeader

from ..core.models import ChunkNode, ChunkingRun
from ..core.service import ChunkerConfig, LineHierarchyChunker
from ..llm.client import HierarchyLLMClient
from ..llm.prompts import load_default_chunk_types
from ..settings import Settings, settings
from .models import (
    ChunkOutput,
    HealthResponse,
    JobResponse,
    NodeOutput,
    ProcessRequest,
    ProcessResult,
    SkillError,
    SkillResponse,
    SkillResponseData,
    SkillResponseRecord,
    SkillRequest,
    StatsOutput,
)

app = FastAPI(title="Line Hierarchy Chunker")
app.state.jobs = {}

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

api_key_header = APIKeyHeader(name="X-API-Key")


def _normalize_config(config: Optional[Dict]) -> Dict:
    """Accept either the raw step_config or the outer chunking.json wrapper."""
    if not config:
        return {}
    if isinstance(config.get("step_config"), dict):
        return dict(config["step_config"])
    return dict(config)


def _merged_chunk_types(config: Dict, catalog_path: Optional[Path]) -> tuple[dict, ...]:
    """Build the chunk-type catalog like the original agentic chunker."""
    defaults = load_default_chunk_types(str(catalog_path) if catalog_path else None)
    custom = list(config.get("custom_chunk_types") or [])
    if custom:
        merged = [
            {
                "name": str(entry["name"]),
                "description": " ".join(str(entry.get("description", "")).split()),
            }
            for entry in custom
        ]
        if not any(entry["name"] == "REST" for entry in merged):
            merged.append(
                {
                    "name": "REST",
                    "description": defaults.get("REST", "Default catch-all type."),
                }
            )
        return tuple(merged)

    return tuple(
        {"name": name, "description": description}
        for name, description in defaults.items()
    )


def _resolve_runtime(config: Optional[Dict]) -> Tuple[Settings, str, ChunkerConfig]:
    """Resolve request-specific settings, provider choice, and chunker config."""
    base = settings
    cfg = _normalize_config(config)
    provider = cfg.get("llm_provider") or base.DEFAULT_LLM_PROVIDER

    overrides: dict[str, object] = {}
    if cfg.get("llm_model"):
        overrides["MODEL_NAME"] = cfg["llm_model"]
    if cfg.get("llm_api_key"):
        if provider == "azure":
            overrides["AZURE_OPENAI_API_KEY"] = cfg["llm_api_key"]
        else:
            overrides["OPENAI_API_KEY"] = cfg["llm_api_key"]
    if cfg.get("reasoning_effort"):
        overrides["REASONING_EFFORT"] = cfg["reasoning_effort"]
    if "temperature" in cfg:
        overrides["TEMPERATURE"] = cfg["temperature"]
    if cfg.get("max_output_tokens") is not None:
        overrides["MAX_OUTPUT_TOKENS"] = cfg["max_output_tokens"]
    if cfg.get("validation_retries") is not None:
        overrides["VALIDATION_RETRIES"] = cfg["validation_retries"]
    if cfg.get("llm_endpoint"):
        if provider == "azure":
            overrides["AZURE_OPENAI_ENDPOINT"] = cfg["llm_endpoint"]
        else:
            overrides["OPENAI_API_BASE"] = cfg["llm_endpoint"]

    request_settings = base.model_copy(update=overrides) if overrides else base
    catalog_path = Path(cfg["catalog_path"]) if cfg.get("catalog_path") else request_settings.PROMPT_CATALOG_PATH
    merged_chunk_types = _merged_chunk_types(cfg, catalog_path)
    stop_chunk_types = frozenset(
        cfg.get("non_recursive_chunk_types")
        or cfg.get("rechunk_skip_types")
        or []
    )
    explicit_force_atomic = cfg.get("force_atomic_chunk_types")
    if explicit_force_atomic is None:
        force_atomic_chunk_types = frozenset(
            entry["name"]
            for entry in cfg.get("custom_chunk_types") or []
            if entry["name"] not in stop_chunk_types
        )
    else:
        force_atomic_chunk_types = frozenset(
            name for name in explicit_force_atomic if name not in stop_chunk_types
        )
    chunker_config = ChunkerConfig(
        split_threshold_tokens=int(cfg.get("split_threshold_tokens") or request_settings.SPLIT_THRESHOLD_TOKENS),
        max_depth=int(cfg.get("max_depth") or request_settings.MAX_DEPTH),
        discovery_parallelism=int(cfg.get("discovery_parallelism") or request_settings.DISCOVERY_PARALLELISM),
        catalog_path=catalog_path,
        stop_chunk_types=stop_chunk_types,
        force_atomic_chunk_types=force_atomic_chunk_types,
        custom_chunk_types=merged_chunk_types,
        additional_prompt=cfg.get("additional_prompt"),
    )
    return request_settings, provider, chunker_config


async def verify_api_key(api_key: str = Security(api_key_header)):
    """Validate the X-API-Key header against the configured PROCESS_API_KEY."""
    if not settings.PROCESS_API_KEY:
        raise HTTPException(status_code=500, detail="PROCESS_API_KEY not configured")
    if api_key != settings.PROCESS_API_KEY:
        raise HTTPException(status_code=401, detail="Invalid API key")


def _to_chunk_output(node: ChunkNode) -> ChunkOutput:
    return ChunkOutput(
        content=node.content,
        start_line=node.start_line,
        end_line=node.end_line,
        depth=node.depth,
        hierarchy_path=node.hierarchy_path,
        rule_type=node.rule_type or ("text_boundary_split" if node.span_type == "fragment" else "line_range"),
        pattern_used=node.pattern_used or node.pattern_family or node.level_name,
        chunk_type=node.chunk_type,
        start_char=node.start_char,
        end_char=node.end_char,
        span_type=node.span_type,
        label=node.label,
        token_estimate=node.token_estimate,
    )


def _to_node_output(node: ChunkNode) -> NodeOutput:
    return NodeOutput(
        start_line=node.start_line,
        end_line=node.end_line,
        start_char=node.start_char,
        end_char=node.end_char,
        depth=node.depth,
        hierarchy_path=node.hierarchy_path,
        span_type=node.span_type,
        creation_method=node.creation_method,
        level_name=node.level_name,
        label=node.label,
        pattern_family=node.pattern_family,
        chunk_type=node.chunk_type,
        token_estimate=node.token_estimate,
        child_count=len(node.children),
        is_leaf=node.is_leaf,
    )


def _node_to_template_rule(node: ChunkNode, parent_chunk_type: Optional[str] = None) -> dict:
    """Convert one node subtree into a line-range template rule."""
    rule: dict[str, object] = {
        "method": "line_range",
        "start": node.start_line,
        "end": node.end_line,
    }
    if node.chunk_type and node.chunk_type != parent_chunk_type:
        rule["chunk_type"] = node.chunk_type
    if node.children:
        rule["children"] = [
            _node_to_template_rule(child, node.chunk_type or parent_chunk_type)
            for child in node.children
        ]
    return rule


def _build_template(run: ChunkingRun) -> dict:
    """Build a best-effort template compatible with the original API."""
    roots = run.root.children or [run.root]
    return {"chunks": [_node_to_template_rule(node) for node in roots]}


def _default_catalog_path() -> Path:
    return Path(__file__).resolve().parents[3] / "agentic_chunker" / "core" / "chunker.toml"


def _load_pattern_registry(catalog_path: Optional[Path], custom_presets: object) -> dict[str, str]:
    """Load predefined regex patterns from the shared TOML and merge custom presets."""
    try:
        import tomllib
    except ModuleNotFoundError:  # pragma: no cover - Python < 3.11
        import tomli as tomllib

    path = catalog_path or _default_catalog_path()
    with open(path, "rb") as handle:
        data = tomllib.load(handle)

    patterns = {
        str(name): str(definition["regex"])
        for name, definition in data.get("presets", {}).items()
    }
    for preset in custom_presets or []:
        if isinstance(preset, dict) and preset.get("name") and preset.get("regex"):
            patterns[str(preset["name"])] = str(preset["regex"])
    return patterns


def _normalize_children(children: object) -> object:
    """Accept both direct child rules and the original ChunkRule wrapper."""
    if isinstance(children, dict) and "rule" in children:
        return children["rule"]
    return children


def _execute_children_rules(
    *,
    children: object,
    lines: list[str],
    start_offset: int,
    depth: int,
    parent_path: str,
    inherited_chunk_type: Optional[str],
    pattern_registry: dict[str, str],
) -> list[ChunkOutput]:
    children = _normalize_children(children)
    if isinstance(children, list):
        outputs: list[ChunkOutput] = []
        for index, rule in enumerate(children):
            outputs.extend(
                _execute_template_rule(
                    rule=rule,
                    lines=lines,
                    start_offset=start_offset,
                    depth=depth,
                    parent_path=f"{parent_path}.{index}",
                    is_top_level=True,
                    inherited_chunk_type=(rule or {}).get("chunk_type") or inherited_chunk_type,
                    pattern_registry=pattern_registry,
                )
            )
        return outputs
    if isinstance(children, dict):
        return _execute_template_rule(
            rule=children,
            lines=lines,
            start_offset=start_offset,
            depth=depth,
            parent_path=parent_path,
            is_top_level=False,
            inherited_chunk_type=inherited_chunk_type,
            pattern_registry=pattern_registry,
        )
    return []


def _leaf_output(
    *,
    content: str,
    start_line: int,
    end_line: int,
    depth: int,
    hierarchy_path: str,
    rule_type: str,
    pattern_used: str,
    chunk_type: Optional[str],
) -> ChunkOutput:
    return ChunkOutput(
        content=content,
        start_line=start_line,
        end_line=end_line,
        depth=depth,
        hierarchy_path=hierarchy_path,
        rule_type=rule_type,
        pattern_used=pattern_used,
        chunk_type=chunk_type,
    )


def _execute_regex_rule(
    *,
    rule: dict,
    lines: list[str],
    start_offset: int,
    depth: int,
    parent_path: str,
    is_top_level: bool,
    inherited_chunk_type: Optional[str],
    pattern_registry: dict[str, str],
) -> list[ChunkOutput]:
    method = rule.get("method")
    chunk_type = str(rule["chunk_type"]) if rule.get("chunk_type") is not None else inherited_chunk_type
    if method == "predefined_split":
        pattern_name = str(rule.get("pattern_name"))
        if pattern_name not in pattern_registry:
            raise ValueError(f"Unknown predefined pattern: {pattern_name}")
        pattern = pattern_registry[pattern_name]
        pattern_used = pattern_name
    else:
        pattern = str(rule.get("pattern") or "")
        pattern_used = pattern

    compiled = re.compile(pattern, re.MULTILINE)
    match_line_indices = [index for index, line in enumerate(lines) if compiled.search(line)]
    if not match_line_indices:
        return []

    boundaries: list[tuple[int, int]] = []
    if match_line_indices[0] > 0:
        boundaries.append((0, match_line_indices[0]))
    for index, start_idx in enumerate(match_line_indices):
        end_idx = match_line_indices[index + 1] if index + 1 < len(match_line_indices) else len(lines)
        boundaries.append((start_idx, end_idx))

    outputs: list[ChunkOutput] = []
    chunk_index = 0
    for chunk_start, chunk_end in boundaries:
        chunk_lines = lines[chunk_start:chunk_end]
        content = "\n".join(chunk_lines)
        if not content.strip():
            continue

        chunk_start_line = start_offset + chunk_start + 1
        chunk_end_line = start_offset + chunk_end
        hierarchy_path = parent_path if is_top_level else f"{parent_path}.{chunk_index}"
        children = rule.get("children")
        heading_lines = rule.get("heading_lines")

        if isinstance(heading_lines, int) and heading_lines > 0:
            if heading_lines >= len(chunk_lines):
                outputs.append(
                    _leaf_output(
                        content=content,
                        start_line=chunk_start_line,
                        end_line=chunk_end_line,
                        depth=depth,
                        hierarchy_path=hierarchy_path,
                        rule_type=method,
                        pattern_used=pattern_used,
                        chunk_type="HEADING",
                    )
                )
                chunk_index += 1
                continue

            body_lines = chunk_lines[heading_lines:]
            body_has_content = any(line.strip() for line in body_lines)
            if not body_has_content:
                outputs.append(
                    _leaf_output(
                        content=content,
                        start_line=chunk_start_line,
                        end_line=chunk_end_line,
                        depth=depth,
                        hierarchy_path=hierarchy_path,
                        rule_type=method,
                        pattern_used=pattern_used,
                        chunk_type="HEADING",
                    )
                )
                chunk_index += 1
                continue

            heading_content = "\n".join(chunk_lines[:heading_lines])
            outputs.append(
                _leaf_output(
                    content=heading_content,
                    start_line=chunk_start_line,
                    end_line=chunk_start_line + heading_lines - 1,
                    depth=depth + 1,
                    hierarchy_path=f"{hierarchy_path}.h",
                    rule_type="heading_extraction",
                    pattern_used=f"first {heading_lines} line(s)",
                    chunk_type="HEADING",
                )
            )

            body_start_offset = start_offset + chunk_start + heading_lines
            body_start_line = body_start_offset + 1
            body_content = "\n".join(body_lines)
            body_outputs = _execute_children_rules(
                children=children,
                lines=body_lines,
                start_offset=body_start_offset,
                depth=depth + 1,
                parent_path=hierarchy_path,
                inherited_chunk_type=chunk_type,
                pattern_registry=pattern_registry,
            ) if children is not None else []

            if body_outputs:
                outputs.extend(body_outputs)
            elif body_content.strip():
                outputs.append(
                    _leaf_output(
                        content=body_content,
                        start_line=body_start_line,
                        end_line=chunk_end_line,
                        depth=depth + 1,
                        hierarchy_path=f"{hierarchy_path}.0",
                        rule_type="heading_extraction",
                        pattern_used="body",
                        chunk_type=chunk_type,
                    )
                )

            chunk_index += 1
            continue

        child_outputs = _execute_children_rules(
            children=children,
            lines=chunk_lines,
            start_offset=start_offset + chunk_start,
            depth=depth + 1,
            parent_path=hierarchy_path,
            inherited_chunk_type=chunk_type,
            pattern_registry=pattern_registry,
        ) if children is not None else []
        if child_outputs:
            outputs.extend(child_outputs)
        else:
            outputs.append(
                _leaf_output(
                    content=content,
                    start_line=chunk_start_line,
                    end_line=chunk_end_line,
                    depth=depth,
                    hierarchy_path=hierarchy_path,
                    rule_type=method,
                    pattern_used=pattern_used,
                    chunk_type=chunk_type,
                )
            )
        chunk_index += 1

    return outputs


def _execute_template_rule(
    *,
    rule: dict,
    lines: list[str],
    start_offset: int,
    depth: int,
    parent_path: str,
    is_top_level: bool,
    inherited_chunk_type: Optional[str],
    pattern_registry: dict[str, str],
) -> list[ChunkOutput]:
    method = rule.get("method")
    if method == "line_range":
        start_idx = int(rule["start"]) - 1 - start_offset
        end_value = rule.get("end")
        end_idx = int(end_value) - start_offset if end_value is not None else len(lines)
        sliced_lines = lines[start_idx:end_idx]
        content = "\n".join(sliced_lines)
        chunk_start_line = start_offset + start_idx + 1
        chunk_end_line = start_offset + min(end_idx, len(lines))
        chunk_type = str(rule["chunk_type"]) if rule.get("chunk_type") is not None else inherited_chunk_type

        child_outputs = _execute_children_rules(
            children=rule.get("children"),
            lines=sliced_lines,
            start_offset=start_offset + start_idx,
            depth=depth + 1,
            parent_path=f"{parent_path}.0",
            inherited_chunk_type=chunk_type,
            pattern_registry=pattern_registry,
        ) if rule.get("children") is not None else []
        if child_outputs:
            return child_outputs
        return [
            _leaf_output(
                content=content,
                start_line=chunk_start_line,
                end_line=chunk_end_line,
                depth=depth,
                hierarchy_path=parent_path,
                rule_type="line_range",
                pattern_used=f"lines {rule['start']}-{rule.get('end') or 'end'}",
                chunk_type=chunk_type,
            )
        ]

    if method in {"regex_split", "predefined_split"}:
        return _execute_regex_rule(
            rule=rule,
            lines=lines,
            start_offset=start_offset,
            depth=depth,
            parent_path=parent_path,
            is_top_level=is_top_level,
            inherited_chunk_type=inherited_chunk_type,
            pattern_registry=pattern_registry,
        )

    raise ValueError(f"Unsupported template method: {method!r}")


def _execute_template(text: str, template_dict: dict, config: Optional[Dict]) -> ProcessResult:
    """Execute an existing template using a local compatibility interpreter."""
    cfg = _normalize_config(config)
    pattern_registry = _load_pattern_registry(
        Path(cfg["catalog_path"]) if cfg.get("catalog_path") else None,
        cfg.get("custom_presets"),
    )
    template_rules = template_dict.get("chunks")
    if not isinstance(template_rules, list):
        raise ValueError("Template must contain a top-level chunks list")

    leaf_chunks: list[ChunkOutput] = []
    lines = text.split("\n")
    for index, rule in enumerate(template_rules):
        if not isinstance(rule, dict):
            raise ValueError("Each template rule must be an object")
        leaf_chunks.extend(
            _execute_template_rule(
                rule=rule,
                lines=lines,
                start_offset=0,
                depth=0,
                parent_path=str(index),
                is_top_level=True,
                inherited_chunk_type=str(rule["chunk_type"]) if rule.get("chunk_type") is not None else None,
                pattern_registry=pattern_registry,
            )
        )

    return ProcessResult(
        chunks=leaf_chunks,
        template=template_dict,
        chunk_count=len(leaf_chunks),
    )


async def _run_line_chunker(text: str, config: Optional[Dict]) -> ProcessResult:
    """Execute the line hierarchy chunker and format a ProcessResult."""
    request_settings, provider, chunker_config = _resolve_runtime(config)
    client = HierarchyLLMClient(request_settings, provider=provider)
    chunker = LineHierarchyChunker(client=client, config=chunker_config)
    try:
        run = await chunker.chunk_text(text)
    finally:
        await client.close()

    leaf_nodes = run.leaf_nodes()
    return ProcessResult(
        chunks=[_to_chunk_output(node) for node in leaf_nodes],
        template=_build_template(run),
        chunk_count=len(leaf_nodes),
        nodes=[_to_node_output(node) for node in run.all_nodes()],
        stats=StatsOutput(
            line_level_calls=run.stats.line_level_calls,
            fragment_calls=run.stats.fragment_calls,
        ),
    )


@app.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    """Return the active service defaults."""
    return HealthResponse(
        status="ok",
        provider=settings.DEFAULT_LLM_PROVIDER,
        model_name=settings.MODEL_NAME,
        split_threshold_tokens=settings.SPLIT_THRESHOLD_TOKENS,
        max_depth=settings.MAX_DEPTH,
        discovery_parallelism=settings.DISCOVERY_PARALLELISM,
    )


@app.post("/api/chunk", response_model=SkillResponse)
async def chunk_skill(request: SkillRequest) -> SkillResponse:
    """Azure skill-compatible chunking endpoint."""
    response_records: list[SkillResponseRecord] = []
    for record in request.values:
        try:
            if record.data.template is not None:
                result = _execute_template(record.data.text, record.data.template, None)
            else:
                result = await _run_line_chunker(record.data.text, None)
            response_records.append(
                SkillResponseRecord(
                    recordId=record.recordId,
                    data=SkillResponseData(
                        chunks=result.chunks,
                        total_chunks=result.chunk_count,
                        template=result.template,
                    ),
                    errors=None,
                    warnings=None,
                )
            )
        except Exception as exc:
            response_records.append(
                SkillResponseRecord(
                    recordId=record.recordId,
                    data=SkillResponseData(),
                    errors=[SkillError(message=str(exc))],
                    warnings=None,
                )
            )
    return SkillResponse(values=response_records)


@app.post("/api/process", response_model=JobResponse)
async def process_document(
    request: ProcessRequest,
    mode: str = Query("sync", pattern="^(sync|async)$"),
    _api_key: None = Security(verify_api_key),
) -> JobResponse:
    """Manual chunking endpoint aligned with the original agentic chunker."""
    job_id = uuid4().hex[:12]
    now = datetime.now(timezone.utc).isoformat()

    if mode == "sync":
        try:
            if request.template is not None:
                result = _execute_template(request.text, request.template, request.config)
            else:
                result = await _run_line_chunker(request.text, request.config)
            return JobResponse(
                job_id=job_id,
                status="completed",
                result=result,
                created_at=now,
                completed_at=datetime.now(timezone.utc).isoformat(),
            )
        except Exception as exc:
            return JobResponse(
                job_id=job_id,
                status="failed",
                error=str(exc),
                created_at=now,
                completed_at=datetime.now(timezone.utc).isoformat(),
            )

    job = JobResponse(job_id=job_id, status="processing", created_at=now)
    app.state.jobs[job_id] = job

    async def _background_process() -> None:
        try:
            if request.template is not None:
                job.result = _execute_template(request.text, request.template, request.config)
            else:
                job.result = await _run_line_chunker(request.text, request.config)
            job.status = "completed"
            job.completed_at = datetime.now(timezone.utc).isoformat()
        except Exception as exc:
            job.status = "failed"
            job.error = str(exc)
            job.completed_at = datetime.now(timezone.utc).isoformat()

    import asyncio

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
