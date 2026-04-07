from __future__ import annotations
import re
from dataclasses import dataclass, field
from typing import Any, Optional
from .config import PATTERN_REGISTRY
from .content_quality import has_substantive_content
from .models import ChunkingTemplate


@dataclass
class Chunk:
    content: str
    start_line: int
    end_line: int
    depth: int
    hierarchy_path: str
    rule_type: str
    pattern_used: str
    chunk_type: Optional[str] = None
    children: list[Chunk] = field(default_factory=list)
    breadcrumb: list[str] = field(default_factory=list)
    heading_line_count: int = 0


class ChunkingExecutor:
    """Recursive engine that applies a ChunkingTemplate to a document string."""

    def __init__(
        self,
        template: ChunkingTemplate,
        regex_registry: Any = None,
        pattern_registry: dict[str, str] | None = None,
        *,
        filter_non_substantive: bool = True,
    ) -> None:
        """
        Initialize the executor.

        Args:
            template: The chunking template to apply.
            regex_registry: Optional object with a `resolve_shorthand(pattern: str) -> str`
                method for resolving `[N]` learned preset references.
            pattern_registry: Optional dict mapping predefined pattern names to regex strings.
                Defaults to the global PATTERN_REGISTRY from config.
        """
        self.template = template
        self.regex_registry = regex_registry
        self._pattern_registry = pattern_registry or PATTERN_REGISTRY
        self._filter_non_substantive = filter_non_substantive

    def execute(self, text: str, *, initial_breadcrumb: list[str] | None = None) -> list[Chunk]:
        """
        Main entry point. Apply the template to the text and return chunks.

        Args:
            text: The document text to chunk.
            initial_breadcrumb: Optional breadcrumb prefix inherited from a parent
                context (e.g. when rechunking an oversized chunk).

        Returns:
            Flat list of all Chunk objects in document order (with children populated for nesting).
        """
        lines = text.split("\n")
        all_chunks: list[Chunk] = []
        breadcrumb = initial_breadcrumb or []

        for idx, rule in enumerate(self.template.chunks):
            hierarchy_path = str(idx)
            # Get chunk_type from the rule if defined
            rule_chunk_type = getattr(rule, "chunk_type", None)
            chunk_type_str = rule_chunk_type.value if rule_chunk_type else None
            chunks = self._apply_rule(
                rule=rule,
                lines=lines,
                start_offset=0,
                depth=0,
                parent_path=hierarchy_path,
                is_top_level=True,
                inherited_chunk_type=chunk_type_str,
                parent_breadcrumb=breadcrumb,
            )
            all_chunks.extend(chunks)

        return all_chunks

    def _apply_rule(
        self,
        rule: LineRange | RegexSplit | PredefinedSplit,
        lines: list[str],
        start_offset: int,
        depth: int,
        parent_path: str,
        is_top_level: bool = False,
        inherited_chunk_type: Optional[str] = None,
        parent_breadcrumb: list[str] | None = None,
    ) -> list[Chunk]:
        """
        Dispatch to the appropriate handler based on rule type.

        Args:
            rule: The rule to apply.
            lines: The lines of text to process.
            start_offset: The line offset in the original document (0-indexed).
            depth: Current nesting depth.
            parent_path: The hierarchy path of the parent.
            is_top_level: Whether this is a top-level rule (uses parent_path as-is).
            inherited_chunk_type: Chunk type inherited from parent (if any).
            parent_breadcrumb: Ancestor heading trail inherited from parent context.

        Returns:
            List of Chunk objects.
        """
        breadcrumb = parent_breadcrumb if parent_breadcrumb is not None else []
        method = getattr(rule, "method", None)
        if method == "line_range":
            return self._apply_line_range(
                rule, lines, start_offset, depth, parent_path, is_top_level, inherited_chunk_type, breadcrumb
            )
        elif method == "regex_split":
            return self._apply_regex_split(
                rule, lines, start_offset, depth, parent_path, is_top_level, inherited_chunk_type, breadcrumb
            )
        elif method == "predefined_split":
            return self._apply_predefined_split(
                rule, lines, start_offset, depth, parent_path, is_top_level, inherited_chunk_type, breadcrumb
            )
        else:
            raise ValueError(f"Unknown rule type: {type(rule)} (method={method!r})")

    def _apply_children(
        self,
        children: Any,
        lines: list[str],
        start_offset: int,
        depth: int,
        parent_path: str,
        inherited_chunk_type: Optional[str] = None,
        parent_breadcrumb: list[str] | None = None,
    ) -> list[Chunk]:
        """Apply children rules — handles both ChunkRule and list-of-rules.

        Args:
            children: Either a ChunkRule (single rule wrapper) or a list of rule objects.
            lines: The lines to apply children rules to.
            start_offset: Line offset in the original document.
            depth: Nesting depth for child chunks.
            parent_path: Hierarchy path prefix for children.
            inherited_chunk_type: Chunk type inherited from parent.
            parent_breadcrumb: Ancestor heading trail inherited from parent context.

        Returns:
            List of child Chunk objects.
        """
        breadcrumb = parent_breadcrumb if parent_breadcrumb is not None else []
        if isinstance(children, list):
            all_chunks: list[Chunk] = []
            for idx, rule in enumerate(children):
                rule_chunk_type = getattr(rule, "chunk_type", None)
                chunk_type_str = rule_chunk_type.value if rule_chunk_type else None
                chunks = self._apply_rule(
                    rule=rule,
                    lines=lines,
                    start_offset=start_offset,
                    depth=depth,
                    parent_path=f"{parent_path}.{idx}",
                    is_top_level=True,
                    inherited_chunk_type=chunk_type_str or inherited_chunk_type,
                    parent_breadcrumb=breadcrumb,
                )
                all_chunks.extend(chunks)
            return all_chunks
        else:
            # ChunkRule wrapper — unwrap and delegate
            return self._apply_rule(
                rule=children.rule,
                lines=lines,
                start_offset=start_offset,
                depth=depth,
                parent_path=parent_path,
                is_top_level=False,
                inherited_chunk_type=inherited_chunk_type,
                parent_breadcrumb=breadcrumb,
            )

    def _apply_heading_and_children(
        self,
        chunk: Chunk,
        chunk_lines: list[str],
        heading_lines: Optional[int],
        children_rule: Optional[Any],
        start_offset: int,
        chunk_start: int,
        depth: int,
        hierarchy_path_for_chunk: str,
        chunk_type: Optional[str],
        chunk_end_line: int,
        parent_breadcrumb: list[str] | None = None,
    ) -> list[Chunk] | None:
        """Handle heading extraction and children processing for a single chunk.

        Instead of creating separate HEADING chunks, heading text is kept in
        the chunk content.  ``heading_line_count`` records how many leading
        lines are heading text, and the heading text is added to the
        breadcrumb trail for child chunks.

        Returns a list of chunks to REPLACE the parent in the result, or None
        to keep the parent as-is (possibly with .children modified).

        Args:
            chunk: The parent chunk being processed.
            chunk_lines: Lines of the chunk content.
            heading_lines: Number of lines to treat as heading, or None.
            children_rule: Children rule to apply, or None.
            start_offset: Line offset in the original document (0-indexed).
            chunk_start: Start index of this chunk within the lines array.
            depth: Current nesting depth.
            hierarchy_path_for_chunk: Hierarchy path for this chunk.
            chunk_type: Effective chunk type string.
            chunk_end_line: End line number (1-indexed) of this chunk.
            parent_breadcrumb: Ancestor heading trail inherited from parent.
        """
        breadcrumb = parent_breadcrumb if parent_breadcrumb is not None else []

        if heading_lines is not None and heading_lines > 0:
            h_count = heading_lines

            if h_count >= len(chunk_lines):
                # Entire chunk is heading text — keep inherited chunk_type,
                # mark heading_line_count, and set breadcrumb from parent.
                chunk.heading_line_count = len(chunk_lines)
                chunk.breadcrumb = list(breadcrumb)
                return None

            # Check if body is empty (only whitespace remaining)
            body_lines = chunk_lines[h_count:]
            body_has_content = any(has_substantive_content(line) for line in body_lines)

            if not body_has_content:
                # Body is empty — treat entire chunk as heading text.
                chunk.heading_line_count = len(chunk_lines)
                chunk.breadcrumb = list(breadcrumb)
                return None

            # Heading text stays in chunk content; record heading_line_count
            chunk.heading_line_count = h_count
            chunk.breadcrumb = list(breadcrumb)

            # Build child breadcrumb with this heading added
            heading_text = "\n".join(chunk_lines[:h_count]).strip()
            child_breadcrumb = breadcrumb + [heading_text]

            body_abs_start = chunk_start + h_count

            if children_rule is not None:
                # Apply children to body lines only
                body_chunks = self._apply_children(
                    children=children_rule,
                    lines=body_lines,
                    start_offset=start_offset + body_abs_start,
                    depth=depth + 1,
                    parent_path=hierarchy_path_for_chunk,
                    inherited_chunk_type=chunk_type,
                    parent_breadcrumb=child_breadcrumb,
                )
                if body_chunks:
                    chunk.children = body_chunks
                    # Keep parent in result (return None) -- children are
                    # accessible via chunk.children for tree walking.
                    return None
            # No children rule, or children produced nothing — leaf chunk
            # keeps full content with heading_line_count set
            return None

        # No heading — set breadcrumb from parent
        chunk.breadcrumb = list(breadcrumb)

        # Apply children normally
        if children_rule is not None:
            child_chunks = self._apply_children(
                children=children_rule,
                lines=chunk_lines,
                start_offset=start_offset + chunk_start,
                depth=depth + 1,
                parent_path=hierarchy_path_for_chunk,
                inherited_chunk_type=chunk_type,
                parent_breadcrumb=breadcrumb,
            )
            chunk.children = child_chunks
            if child_chunks:
                return child_chunks

        return None

    def _apply_line_range(
        self,
        rule: LineRange,
        lines: list[str],
        start_offset: int,
        depth: int,
        parent_path: str,
        is_top_level: bool,
        inherited_chunk_type: Optional[str] = None,
        parent_breadcrumb: list[str] | None = None,
    ) -> list[Chunk]:
        """
        Apply a LineRange rule.

        Args:
            rule: The LineRange rule.
            lines: The lines to slice.
            start_offset: The line offset in the original document.
            depth: Current nesting depth.
            parent_path: The hierarchy path.
            is_top_level: Whether this is a top-level rule.
            inherited_chunk_type: Chunk type inherited from parent (if any).
            parent_breadcrumb: Ancestor heading trail.

        Returns:
            List containing one Chunk (possibly with children).
        """
        breadcrumb = parent_breadcrumb if parent_breadcrumb is not None else []

        # Convert 1-indexed absolute document line numbers to 0-indexed local array indices
        start_idx = rule.start - 1 - start_offset
        end_idx = (rule.end - start_offset) if rule.end is not None else len(lines)

        # Slice the lines
        sliced_lines = lines[start_idx:end_idx]
        content = "\n".join(sliced_lines)

        if self._filter_non_substantive and not has_substantive_content(content):
            return []

        # Calculate actual line numbers in original document
        chunk_start_line = start_offset + start_idx + 1  # 1-indexed
        chunk_end_line = start_offset + min(end_idx, len(lines))

        # Determine chunk type: use inherited if no explicit type on this rule
        effective_chunk_type = inherited_chunk_type
        if rule.chunk_type is not None:
            effective_chunk_type = rule.chunk_type.value

        chunk = Chunk(
            content=content,
            start_line=chunk_start_line,
            end_line=chunk_end_line,
            depth=depth,
            hierarchy_path=parent_path,
            rule_type="line_range",
            pattern_used=f"lines {rule.start}-{rule.end or 'end'}",
            chunk_type=effective_chunk_type,
            breadcrumb=list(breadcrumb),
        )

        result = [chunk]

        # Recurse into children if present, passing the effective chunk type.
        # line_range uses parent_path + ".0" for children paths (historical convention).
        replacement = self._apply_heading_and_children(
            chunk, sliced_lines, rule.heading_lines, rule.children,
            start_offset, start_idx, depth,
            f"{parent_path}.0", effective_chunk_type, chunk_end_line,
            parent_breadcrumb=breadcrumb)
        if replacement is not None:
            result = replacement

        return result

    def _apply_regex_split(
        self,
        rule: RegexSplit,
        lines: list[str],
        start_offset: int,
        depth: int,
        parent_path: str,
        is_top_level: bool,
        inherited_chunk_type: Optional[str] = None,
        parent_breadcrumb: list[str] | None = None,
    ) -> list[Chunk]:
        """
        Apply a RegexSplit rule.

        Args:
            rule: The RegexSplit rule.
            lines: The lines to split.
            start_offset: The line offset in the original document.
            depth: Current nesting depth.
            parent_path: The hierarchy path.
            is_top_level: Whether this is a top-level rule.
            inherited_chunk_type: Chunk type inherited from parent (if any).
            parent_breadcrumb: Ancestor heading trail.

        Returns:
            List of Chunk objects.
        """
        pattern_str = rule.pattern

        # Check if pattern is a shorthand reference like [3]
        if self._is_shorthand_reference(pattern_str):
            if self.regex_registry is None:
                raise ValueError(
                    f"Shorthand reference '{pattern_str}' requires a regex_registry"
                )
            pattern_str = self.regex_registry.resolve_shorthand(pattern_str)

        # Determine chunk type: use inherited if no explicit type on this rule
        effective_chunk_type = inherited_chunk_type
        if rule.chunk_type is not None:
            effective_chunk_type = rule.chunk_type.value

        return self._split_by_regex(
            lines=lines,
            pattern_str=pattern_str,
            start_offset=start_offset,
            depth=depth,
            parent_path=parent_path,
            children_rule=rule.children,
            rule_type="regex_split",
            pattern_used=pattern_str,
            is_top_level=is_top_level,
            chunk_type=effective_chunk_type,
            heading_lines=rule.heading_lines,
            parent_breadcrumb=parent_breadcrumb,
        )

    def _apply_predefined_split(
        self,
        rule: PredefinedSplit,
        lines: list[str],
        start_offset: int,
        depth: int,
        parent_path: str,
        is_top_level: bool,
        inherited_chunk_type: Optional[str] = None,
        parent_breadcrumb: list[str] | None = None,
    ) -> list[Chunk]:
        """
        Apply a PredefinedSplit rule.

        Args:
            rule: The PredefinedSplit rule.
            lines: The lines to split.
            start_offset: The line offset in the original document.
            depth: Current nesting depth.
            parent_path: The hierarchy path.
            is_top_level: Whether this is a top-level rule.
            inherited_chunk_type: Chunk type inherited from parent (if any).
            parent_breadcrumb: Ancestor heading trail.

        Returns:
            List of Chunk objects.
        """
        pattern_str = self._pattern_registry[rule.pattern_name.value]

        # Determine chunk type: use inherited if no explicit type on this rule
        effective_chunk_type = inherited_chunk_type
        if rule.chunk_type is not None:
            effective_chunk_type = rule.chunk_type.value

        return self._split_by_regex(
            lines=lines,
            pattern_str=pattern_str,
            start_offset=start_offset,
            depth=depth,
            parent_path=parent_path,
            children_rule=rule.children,
            rule_type="predefined_split",
            pattern_used=rule.pattern_name.value,
            is_top_level=is_top_level,
            chunk_type=effective_chunk_type,
            heading_lines=rule.heading_lines,
            parent_breadcrumb=parent_breadcrumb,
        )

    def _split_by_regex(
        self,
        lines: list[str],
        pattern_str: str,
        start_offset: int,
        depth: int,
        parent_path: str,
        children_rule: Optional[Any],
        rule_type: str,
        pattern_used: str,
        is_top_level: bool,
        chunk_type: Optional[str] = None,
        heading_lines: Optional[int] = None,
        parent_breadcrumb: list[str] | None = None,
    ) -> list[Chunk]:
        """
        Shared logic for RegexSplit and PredefinedSplit.

        Walk lines - each match starts a new chunk boundary.
        Text before the first match is the first chunk (if non-empty).

        When heading_lines is set, the first N lines of each chunk are
        kept in the chunk content with heading_line_count set, and their
        text is added to the breadcrumb trail for child chunks.
        """
        breadcrumb = parent_breadcrumb if parent_breadcrumb is not None else []
        compiled_pattern = re.compile(pattern_str, re.MULTILINE)

        # Find all line indices where the pattern matches
        match_line_indices: list[int] = []
        for idx, line in enumerate(lines):
            if compiled_pattern.search(line):
                match_line_indices.append(idx)

        # Build chunk boundaries
        boundaries: list[tuple[int, int]] = []

        if not match_line_indices:
            # No matches found -- return empty list to avoid duplicating
            # the parent chunk when this is called as a child rule.
            return []
        else:
            # Text before first match (if any)
            if match_line_indices[0] > 0:
                boundaries.append((0, match_line_indices[0]))

            # Each match starts a new chunk
            for i, start_idx in enumerate(match_line_indices):
                if i + 1 < len(match_line_indices):
                    end_idx = match_line_indices[i + 1]
                else:
                    end_idx = len(lines)
                boundaries.append((start_idx, end_idx))

        # Create chunks from boundaries
        result: list[Chunk] = []
        chunk_index = 0

        for chunk_start, chunk_end in boundaries:
            chunk_lines = lines[chunk_start:chunk_end]
            content = "\n".join(chunk_lines)

            # Skip blank or punctuation-only chunks in normal runtime execution.
            if self._filter_non_substantive and not has_substantive_content(content):
                continue

            # Calculate actual line numbers
            chunk_start_line = start_offset + chunk_start + 1  # 1-indexed
            chunk_end_line = start_offset + chunk_end

            if is_top_level:
                hierarchy_path_for_chunk = parent_path
            else:
                hierarchy_path_for_chunk = f"{parent_path}.{chunk_index}"

            chunk = Chunk(
                content=content,
                start_line=chunk_start_line,
                end_line=chunk_end_line,
                depth=depth,
                hierarchy_path=hierarchy_path_for_chunk,
                rule_type=rule_type,
                pattern_used=pattern_used,
                chunk_type=chunk_type,
                breadcrumb=list(breadcrumb),
            )

            result.append(chunk)

            replacement = self._apply_heading_and_children(
                chunk, chunk_lines, heading_lines, children_rule,
                start_offset, chunk_start, depth,
                hierarchy_path_for_chunk, chunk_type,
                chunk_end_line,
                parent_breadcrumb=breadcrumb)
            if replacement is not None:
                result.pop()
                result.extend(replacement)

            chunk_index += 1

        return result

    def _is_shorthand_reference(self, pattern: str) -> bool:
        """
        Check if a pattern is a shorthand reference like [3].

        Args:
            pattern: The pattern string to check.

        Returns:
            True if it's a shorthand reference, False otherwise.
        """
        return pattern.startswith("[") and "]" in pattern
