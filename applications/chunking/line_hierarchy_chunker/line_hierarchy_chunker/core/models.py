"""Internal models used by the line hierarchy chunker."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

SpanType = Literal["line", "fragment"]
CreationMethod = Literal["root", "line_level", "fragment_boundary"]


@dataclass
class ChunkNode:
    """One node in the chunk hierarchy."""

    content: str
    start_line: int
    end_line: int
    start_char: int
    end_char: int
    depth: int
    hierarchy_path: str
    span_type: SpanType
    creation_method: CreationMethod
    token_estimate: int
    level_name: str | None = None
    label: str | None = None
    pattern_family: str | None = None
    chunk_type: str | None = None
    rule_type: str | None = None
    pattern_used: str | None = None
    children: list["ChunkNode"] = field(default_factory=list)

    @property
    def is_leaf(self) -> bool:
        """Return whether this node has no children."""
        return not self.children


@dataclass
class ChunkingStats:
    """Simple counters for one chunking run."""

    line_level_calls: int = 0
    fragment_calls: int = 0


@dataclass
class ChunkingRun:
    """The full result of one chunking pass."""

    root: ChunkNode
    stats: ChunkingStats

    def all_nodes(self) -> list[ChunkNode]:
        """Return every node in depth-first order."""
        return list(_walk_nodes(self.root))

    def leaf_nodes(self) -> list[ChunkNode]:
        """Return leaf nodes in document order."""
        return [node for node in self.all_nodes() if node.is_leaf]


def _walk_nodes(node: ChunkNode):
    yield node
    for child in node.children:
        yield from _walk_nodes(child)
