"""Breadth-first line hierarchy chunking service."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from ..llm.models import FragmentBoundaryResponse, NextLevelResponse
from .document import DocumentIndex
from .models import ChunkNode, ChunkingRun, ChunkingStats


class HierarchyClientProtocol(Protocol):
    """Protocol implemented by the real LLM client and test doubles."""

    async def detect_next_level(
        self,
        text: str,
        *,
        depth: int,
        global_start_line: int,
        global_end_line: int,
        token_estimate: int,
        catalog_path: str | None = None,
        custom_chunk_types: list[dict] | None = None,
        additional_prompt: str | None = None,
        current_chunk_type: str | None = None,
        stop_chunk_types: set[str] | None = None,
    ) -> NextLevelResponse:
        ...

    async def split_single_line(
        self,
        text: str,
        *,
        line_number: int,
        token_estimate: int,
        split_threshold_tokens: int,
        catalog_path: str | None = None,
    ) -> FragmentBoundaryResponse:
        ...


@dataclass(frozen=True)
class ChunkerConfig:
    """Runtime configuration for one chunking request."""

    split_threshold_tokens: int
    max_depth: int
    discovery_parallelism: int
    catalog_path: Path | None = None
    stop_chunk_types: frozenset[str] = frozenset()
    force_atomic_chunk_types: frozenset[str] = frozenset()
    custom_chunk_types: tuple[dict, ...] = ()
    additional_prompt: str | None = None


def estimate_tokens(text: str) -> int:
    """Rough token estimate used for the split threshold."""
    return max(1, len(text) // 4)


class LineHierarchyChunker:
    """Chunk a document one hierarchy level at a time."""

    def __init__(self, *, client: HierarchyClientProtocol, config: ChunkerConfig) -> None:
        self._client = client
        self._config = config

    async def chunk_text(self, text: str) -> ChunkingRun:
        """Chunk a document using breadth-first hierarchy discovery."""
        document = DocumentIndex(text)
        stats = ChunkingStats()
        root = document.scope_from_lines(
            start_line=1,
            end_line=document.line_count,
            depth=0,
            hierarchy_path="0",
            span_type="line",
            creation_method="root",
            level_name="document",
            chunk_type=None,
            token_estimate=estimate_tokens(text),
        )

        frontier = [root] if self._should_attempt_split(root) else []
        semaphore = asyncio.Semaphore(max(1, self._config.discovery_parallelism))

        while frontier:
            async def _split_one(node: ChunkNode) -> tuple[ChunkNode, list[ChunkNode]]:
                async with semaphore:
                    children = await self._split_node(document, node, stats)
                    return node, children

            results = await asyncio.gather(*[_split_one(node) for node in frontier])
            next_frontier: list[ChunkNode] = []
            for node, children in results:
                if not children:
                    continue
                node.children = children
                next_frontier.extend(
                    child for child in children if self._should_attempt_split(child)
                )
            frontier = next_frontier

        return ChunkingRun(root=root, stats=stats)

    def _should_attempt_split(self, node: ChunkNode) -> bool:
        if node.depth >= self._config.max_depth:
            return False
        if node.chunk_type in self._config.stop_chunk_types:
            return False
        if node.chunk_type in self._config.force_atomic_chunk_types:
            return True
        return (
            node.token_estimate > self._config.split_threshold_tokens
        )

    async def _split_node(
        self,
        document: DocumentIndex,
        node: ChunkNode,
        stats: ChunkingStats,
    ) -> list[ChunkNode]:
        if not self._should_attempt_split(node):
            return []

        if node.start_line == node.end_line:
            stats.fragment_calls += 1
            return await self._split_single_line(document, node)

        stats.line_level_calls += 1
        return await self._split_line_scope(document, node)

    async def _split_line_scope(
        self,
        document: DocumentIndex,
        node: ChunkNode,
    ) -> list[ChunkNode]:
        catalog_path = str(self._config.catalog_path) if self._config.catalog_path else None
        response = await self._client.detect_next_level(
            node.content,
            depth=node.depth,
            global_start_line=node.start_line,
            global_end_line=node.end_line,
            token_estimate=node.token_estimate,
            catalog_path=catalog_path,
            custom_chunk_types=list(self._config.custom_chunk_types),
            additional_prompt=self._config.additional_prompt if node.depth == 0 else None,
            current_chunk_type=node.chunk_type,
            stop_chunk_types=set(self._config.stop_chunk_types),
        )
        if not response.should_split or len(response.segments) < 2:
            return []

        children: list[ChunkNode] = []
        for index, segment in enumerate(response.segments):
            child = document.child_from_local_lines(
                node,
                local_start_line=segment.start_line,
                local_end_line=segment.end_line,
                depth=node.depth + 1,
                hierarchy_path=f"{node.hierarchy_path}.{index}",
                level_name=response.level_name,
                label=segment.label,
                pattern_family=segment.pattern_family,
                chunk_type=segment.chunk_type or node.chunk_type,
                token_estimate=estimate_tokens(
                    self._slice_local_lines(node.content, segment.start_line, segment.end_line)
                ),
            )
            child.pattern_used = segment.pattern_family or response.level_name or "line_hierarchy"
            children.append(child)
        return children

    async def _split_single_line(
        self,
        document: DocumentIndex,
        node: ChunkNode,
    ) -> list[ChunkNode]:
        catalog_path = str(self._config.catalog_path) if self._config.catalog_path else None
        try:
            response = await self._client.split_single_line(
                node.content,
                line_number=node.start_line,
                token_estimate=node.token_estimate,
                split_threshold_tokens=self._config.split_threshold_tokens,
                catalog_path=catalog_path,
            )
        except Exception:
            # Fragment splitting is only a fallback. If it fails, keep the line as-is.
            return []
        if not response.should_split or not response.boundaries:
            return []

        return document.fragment_children_from_boundaries(
            node,
            boundaries=response.boundaries,
            level_name="fragment",
            token_estimator=estimate_tokens,
        )

    @staticmethod
    def _slice_local_lines(text: str, start_line: int, end_line: int) -> str:
        lines = text.split("\n")
        return "\n".join(lines[start_line - 1:end_line])
