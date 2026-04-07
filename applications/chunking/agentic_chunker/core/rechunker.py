"""Recursive template refinement for oversized chunks."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .executor import Chunk, ChunkingExecutor
from .validation import DEFAULT_RULES, MaximumLeafChunkSizeRule, Validator

if TYPE_CHECKING:
    from ..llm.client import ChunkingClient
    from .models import ChunkingTemplate

logger = logging.getLogger(__name__)

_SKIP_TYPES = {"HEADER", "FOOTER", "TABLE_OF_CONTENT"}


@dataclass(frozen=True)
class MaterializedLeafChunk:
    """Explicit leaf chunk used during recursive rechunking."""

    path: tuple[int, ...]
    hierarchy_path: str
    start_line: int
    end_line: int
    depth: int
    chunk_type: str | None
    content: str


@dataclass(frozen=True)
class RechunkPatch:
    """Pure replacement patch for one leaf rule."""

    target_path: tuple[int, ...]
    replacement_rule: dict[str, Any]
    source_hierarchy_path: str
    start_line: int


@dataclass(frozen=True)
class RechunkResult:
    """Final recursive rechunking output."""

    template: ChunkingTemplate
    chunks: list[Chunk]


async def rechunk_oversized(
    text: str,
    template: ChunkingTemplate,
    client: ChunkingClient,
    *,
    learned_presets: list[dict] | None = None,
    chunking_config: dict | None = None,
    regex_registry: Any = None,
    pattern_registry: dict[str, str] | None = None,
    max_chars: int,
    skip_types: set[str] | None = None,
    max_depth: int = 3,
    validation_retries: int = 2,
    parallelism: int = 4,
    tracer: Any | None = None,
) -> RechunkResult:
    """Recursively refine oversized chunks into smaller explicit line ranges."""
    initial_chunks = _execute_template(template, text, regex_registry, pattern_registry)
    if not any(
        _is_oversized(
            chunk.content,
            chunk.chunk_type,
            max_chars,
            skip_types,
            line_count=chunk.end_line - chunk.start_line + 1,
        )
        for chunk in initial_chunks
    ):
        return RechunkResult(template=template, chunks=initial_chunks)

    effective_skip = skip_types if skip_types is not None else _SKIP_TYPES
    working_rules = [_chunk_to_rule_dict(chunk) for chunk in initial_chunks]
    lines = text.split("\n")
    template_cls = template.__class__
    blocked_paths: set[tuple[int, ...]] = set()
    round_num = 0

    if tracer and tracer.enabled:
        tracer.write_chunks("rechunk_initial", [
            {"chunk_type": c.chunk_type, "start_line": c.start_line, "end_line": c.end_line,
             "depth": c.depth, "hierarchy_path": c.hierarchy_path, "content": c.content}
            for c in initial_chunks
        ])

    while True:
        round_num += 1
        leaf_chunks = _enumerate_leaf_chunks(working_rules, lines)
        oversized = [
            chunk for chunk in leaf_chunks
            if _is_oversized(
                chunk.content,
                chunk.chunk_type,
                max_chars,
                effective_skip,
                line_count=chunk.end_line - chunk.start_line + 1,
            )
            and chunk.depth < max_depth
            and chunk.path not in blocked_paths
        ]
        if not oversized:
            if tracer and tracer.enabled:
                tracer.write_rechunk_targets(round_num, [])
            break

        if tracer and tracer.enabled:
            tracer.write_rechunk_targets(round_num, [
                {"hierarchy_path": c.hierarchy_path, "chunk_type": c.chunk_type,
                 "char_count": len(c.content), "depth": c.depth}
                for c in oversized
            ])

        patches, failed_paths = await _rechunk_frontier(
            oversized,
            client=client,
            learned_presets=learned_presets,
            chunking_config=chunking_config,
            regex_registry=regex_registry,
            pattern_registry=pattern_registry,
            max_chars=max_chars,
            validation_retries=validation_retries,
            parallelism=parallelism,
            tracer=tracer,
            round_num=round_num,
        )
        blocked_paths.update(failed_paths)
        if not patches:
            break

        if tracer and tracer.enabled:
            tracer.write_rechunk_patches(round_num, [
                {"target_path": list(p.target_path), "hierarchy_path": p.source_hierarchy_path}
                for p in patches
            ])

        for patch in sorted(patches, key=lambda item: (item.start_line, item.source_hierarchy_path)):
            _apply_patch(working_rules, patch.target_path, patch.replacement_rule)

    final_template = template_cls.model_validate({"chunks": working_rules})
    executor = ChunkingExecutor(
        final_template,
        regex_registry=regex_registry,
        pattern_registry=pattern_registry,
    )
    all_chunks = executor.execute(text)
    final_chunks = _collect_leaves(all_chunks)
    return RechunkResult(template=final_template, chunks=final_chunks)


def _execute_template(
    template: ChunkingTemplate,
    text: str,
    regex_registry: Any,
    pattern_registry: dict[str, str] | None,
) -> list[Chunk]:
    executor = ChunkingExecutor(
        template,
        regex_registry=regex_registry,
        pattern_registry=pattern_registry,
    )
    return executor.execute(text)


def _chunk_to_rule_dict(
    chunk: Chunk,
    *,
    line_offset: int = 0,
    fallback_chunk_type: str | None = None,
) -> dict[str, Any]:
    rule: dict[str, Any] = {
        "method": "line_range",
        "start": chunk.start_line + line_offset,
        "end": chunk.end_line + line_offset,
    }
    chunk_type = chunk.chunk_type or fallback_chunk_type
    if chunk_type is not None:
        rule["chunk_type"] = chunk_type
    if chunk.heading_line_count > 0:
        rule["heading_lines"] = chunk.heading_line_count
    if chunk.children:
        rule["children"] = [
            _chunk_to_rule_dict(
                child,
                line_offset=line_offset,
                fallback_chunk_type=chunk_type,
            )
            for child in chunk.children
        ]
    return rule


def _enumerate_leaf_chunks(
    rules: list[dict[str, Any]],
    lines: list[str],
    *,
    parent_path: tuple[int, ...] = (),
) -> list[MaterializedLeafChunk]:
    result: list[MaterializedLeafChunk] = []
    for idx, rule in enumerate(rules):
        current_path = parent_path + (idx,)
        children = rule.get("children") or []
        if children:
            result.extend(
                _enumerate_leaf_chunks(children, lines, parent_path=current_path)
            )
            continue

        start_line = int(rule["start"])
        end_line = int(rule.get("end") or len(lines))
        content = "\n".join(lines[start_line - 1:end_line])
        hierarchy_path = ".".join(str(part) for part in current_path)
        result.append(
            MaterializedLeafChunk(
                path=current_path,
                hierarchy_path=hierarchy_path,
                start_line=start_line,
                end_line=end_line,
                depth=len(current_path) - 1,
                chunk_type=rule.get("chunk_type"),
                content=content,
            )
        )
    return result


def _materialized_leaf_to_chunk(chunk: MaterializedLeafChunk) -> Chunk:
    return Chunk(
        content=chunk.content,
        start_line=chunk.start_line,
        end_line=chunk.end_line,
        depth=chunk.depth,
        hierarchy_path=chunk.hierarchy_path,
        rule_type="line_range",
        pattern_used=f"lines {chunk.start_line}-{chunk.end_line}",
        chunk_type=chunk.chunk_type,
        children=[],
    )


def _collect_leaves(chunks: list[Chunk]) -> list[Chunk]:
    """Recursively collect leaf chunks (those with no children)."""
    leaves: list[Chunk] = []
    for chunk in chunks:
        if chunk.children:
            leaves.extend(_collect_leaves(chunk.children))
        else:
            leaves.append(chunk)
    return leaves


def _is_oversized(
    content: str,
    chunk_type: str | None,
    max_chars: int,
    skip_types: set[str] | None,
    *,
    line_count: int,
) -> bool:
    effective_skip = skip_types if skip_types is not None else _SKIP_TYPES
    if chunk_type in effective_skip:
        return False
    if len(content) <= max_chars:
        return False
    # A single oversized line cannot be split further by the line-based rechunker.
    return line_count > 1


async def _rechunk_frontier(
    chunks: list[MaterializedLeafChunk],
    *,
    client: ChunkingClient,
    learned_presets: list[dict] | None,
    chunking_config: dict | None,
    regex_registry: Any,
    pattern_registry: dict[str, str] | None,
    max_chars: int,
    validation_retries: int,
    parallelism: int,
    tracer: Any | None = None,
    round_num: int = 0,
) -> tuple[list[RechunkPatch], set[tuple[int, ...]]]:
    semaphore = asyncio.Semaphore(max(1, parallelism))
    validator = Validator(
        rules=[*DEFAULT_RULES, MaximumLeafChunkSizeRule(max_chars)],
        pattern_registry=pattern_registry,
    )

    async def _run_one(chunk: MaterializedLeafChunk) -> RechunkPatch | None:
        async with semaphore:
            return await _rechunk_single(
                chunk,
                client=client,
                learned_presets=learned_presets,
                chunking_config=chunking_config,
                regex_registry=regex_registry,
                pattern_registry=pattern_registry,
                max_chars=max_chars,
                validation_retries=validation_retries,
                validator=validator,
                tracer=tracer,
                round_num=round_num,
            )

    results = await asyncio.gather(*[_run_one(chunk) for chunk in chunks], return_exceptions=True)

    patches: list[RechunkPatch] = []
    failed_paths: set[tuple[int, ...]] = set()
    for chunk, result in zip(chunks, results, strict=True):
        if isinstance(result, Exception):
            logger.warning("Recursive rechunk failed for %s: %s", chunk.hierarchy_path, result)
            failed_paths.add(chunk.path)
            continue
        if result is not None:
            patches.append(result)
        else:
            failed_paths.add(chunk.path)
    return patches, failed_paths


async def _rechunk_single(
    chunk: MaterializedLeafChunk,
    *,
    client: ChunkingClient,
    learned_presets: list[dict] | None,
    chunking_config: dict | None,
    regex_registry: Any,
    pattern_registry: dict[str, str] | None,
    max_chars: int,
    validation_retries: int,
    validator: Validator,
    tracer: Any | None = None,
    round_num: int = 0,
) -> RechunkPatch | None:
    from ..llm.client import RechunkContext

    logger.info(
        "Recursive rechunking %s (%d chars > %d max)",
        chunk.hierarchy_path,
        len(chunk.content),
        max_chars,
    )
    result = await client.generate(
        chunk.content,
        learned_presets=learned_presets,
        max_retries=validation_retries,
        chunking_config=chunking_config,
        validator_override=validator,
        generation_mode="rechunk",
        rechunk_context=RechunkContext(
            hierarchy_path=chunk.hierarchy_path,
            chunk_type=chunk.chunk_type,
            max_chars=max_chars,
        ),
        tracer=tracer,
    )
    if result.error or result.template is None:
        logger.warning(
            "Recursive rechunk generation failed for %s: %s",
            chunk.hierarchy_path,
            result.error,
        )
        if tracer and tracer.enabled:
            tracer.write_rechunk_result(round_num, chunk.hierarchy_path, None, None, error=result.error)
        return None

    local_chunks = _execute_template(result.template, chunk.content, regex_registry, pattern_registry)

    if tracer and tracer.enabled:
        import dataclasses
        tracer.write_rechunk_result(
            round_num, chunk.hierarchy_path,
            sub_template=result.template.model_dump(),
            local_chunks=[dataclasses.asdict(c) for c in local_chunks],
        )

    if len(local_chunks) <= 1:
        logger.warning(
            "Recursive rechunk produced %d chunk(s) for %s; keeping original",
            len(local_chunks),
            chunk.hierarchy_path,
        )
        return None

    child_rules = [
        _chunk_to_rule_dict(
            local_chunk,
            line_offset=chunk.start_line - 1,
            fallback_chunk_type=chunk.chunk_type,
        )
        for local_chunk in local_chunks
    ]
    replacement_rule = {
        "method": "line_range",
        "start": chunk.start_line,
        "end": chunk.end_line,
        "children": child_rules,
    }
    return RechunkPatch(
        target_path=chunk.path,
        replacement_rule=replacement_rule,
        source_hierarchy_path=chunk.hierarchy_path,
        start_line=chunk.start_line,
    )


def _apply_patch(
    rules: list[dict[str, Any]],
    target_path: tuple[int, ...],
    replacement_rule: dict[str, Any],
) -> None:
    cursor = rules
    for idx in target_path[:-1]:
        cursor = cursor[idx].setdefault("children", [])
    cursor[target_path[-1]] = replacement_rule
