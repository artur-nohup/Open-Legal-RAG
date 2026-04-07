"""Document helpers for line and character offset tracking."""

from __future__ import annotations

from .boundaries import resolve_boundary_positions
from .models import ChunkNode


class DocumentIndex:
    """Index document lines and map them to global character offsets."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.lines = text.split("\n")
        self._line_start_offsets = self._build_line_start_offsets(self.lines)

    @staticmethod
    def _build_line_start_offsets(lines: list[str]) -> list[int]:
        offsets: list[int] = []
        cursor = 0
        for index, line in enumerate(lines):
            offsets.append(cursor)
            cursor += len(line)
            if index + 1 < len(lines):
                cursor += 1
        return offsets

    @property
    def line_count(self) -> int:
        """Return the total number of logical lines in the document."""
        return len(self.lines)

    def line_start_offset(self, line_number: int) -> int:
        """Return the global start offset for a 1-indexed line."""
        return self._line_start_offsets[line_number - 1]

    def line_end_offset(self, line_number: int) -> int:
        """Return the global exclusive end offset for a 1-indexed line."""
        return self.line_start_offset(line_number) + len(self.lines[line_number - 1])

    def offsets_for_lines(self, start_line: int, end_line: int) -> tuple[int, int]:
        """Return the global char offsets for an inclusive line range."""
        start_char = self.line_start_offset(start_line)
        end_char = self.line_end_offset(end_line)
        return start_char, end_char

    def scope_from_lines(
        self,
        *,
        start_line: int,
        end_line: int,
        depth: int,
        hierarchy_path: str,
        span_type: str = "line",
        creation_method: str = "line_level",
        level_name: str | None = None,
        label: str | None = None,
        pattern_family: str | None = None,
        chunk_type: str | None = None,
        token_estimate: int = 0,
    ) -> ChunkNode:
        """Build a chunk node from a global line range."""
        start_char, end_char = self.offsets_for_lines(start_line, end_line)
        return ChunkNode(
            content=self.text[start_char:end_char],
            start_line=start_line,
            end_line=end_line,
            start_char=start_char,
            end_char=end_char,
            depth=depth,
            hierarchy_path=hierarchy_path,
            span_type=span_type,
            creation_method=creation_method,
            level_name=level_name,
            label=label,
            pattern_family=pattern_family,
            chunk_type=chunk_type,
            rule_type="line_range",
            pattern_used=f"lines {start_line}-{end_line}",
            token_estimate=token_estimate,
        )

    def child_from_local_lines(
        self,
        parent: ChunkNode,
        *,
        local_start_line: int,
        local_end_line: int,
        depth: int,
        hierarchy_path: str,
        level_name: str | None = None,
        label: str | None = None,
        pattern_family: str | None = None,
        chunk_type: str | None = None,
        token_estimate: int = 0,
    ) -> ChunkNode:
        """Build a child node using line numbers local to the parent node."""
        global_start = parent.start_line + local_start_line - 1
        global_end = parent.start_line + local_end_line - 1
        return self.scope_from_lines(
            start_line=global_start,
            end_line=global_end,
            depth=depth,
            hierarchy_path=hierarchy_path,
            span_type="line",
            creation_method="line_level",
            level_name=level_name,
            label=label,
            pattern_family=pattern_family,
            chunk_type=chunk_type,
            token_estimate=token_estimate,
        )

    def fragment_children_from_boundaries(
        self,
        parent: ChunkNode,
        *,
        boundaries: list[str],
        level_name: str,
        token_estimator,
    ) -> list[ChunkNode]:
        """Split a single-line node into smaller fragment children."""
        if parent.start_line != parent.end_line:
            raise ValueError("Fragment splitting is only supported for single-line nodes")

        scope_text = parent.content
        boundary_positions = resolve_boundary_positions(scope_text, boundaries)

        ranges: list[tuple[int, int]] = []
        if boundary_positions and boundary_positions[0] > 0:
            ranges.append((0, boundary_positions[0]))
        for index, start in enumerate(boundary_positions):
            end = boundary_positions[index + 1] if index + 1 < len(boundary_positions) else len(scope_text)
            ranges.append((start, end))

        children: list[ChunkNode] = []
        for index, (start, end) in enumerate(ranges):
            content = scope_text[start:end]
            if not content.strip():
                continue
            start_char = parent.start_char + start
            end_char = parent.start_char + end
            children.append(
                ChunkNode(
                    content=content,
                    start_line=parent.start_line,
                    end_line=parent.end_line,
                    start_char=start_char,
                    end_char=end_char,
                    depth=parent.depth + 1,
                    hierarchy_path=f"{parent.hierarchy_path}.{index}",
                    span_type="fragment",
                    creation_method="fragment_boundary",
                    level_name=level_name,
                    label=f"fragment {index + 1}",
                    pattern_family="text_boundary",
                    chunk_type=parent.chunk_type,
                    rule_type="text_boundary_split",
                    pattern_used="text_boundary",
                    token_estimate=token_estimator(content),
                )
            )
        return children
