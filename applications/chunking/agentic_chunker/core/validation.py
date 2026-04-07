"""Modular validation rules for chunking template quality.

Each rule is a subclass of ``ValidationRule``.  To add a new rule:
1. Subclass ``ValidationRule``.
2. Set ``name`` and (optionally) ``needs_execution = True``.
3. Implement ``check(ctx) -> list[ValidationError]``.
4. Append an instance to ``DEFAULT_RULES`` (or pass a custom list to ``Validator``).

The ``Validator`` runs rules in two phases:
  - **Static** (``needs_execution=False``): inspects the template only.
  - **Dynamic** (``needs_execution=True``): also uses the chunks produced by
    executing the template against the document.
"""

from __future__ import annotations

import logging
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from .config import PATTERN_REGISTRY
from .content_quality import has_substantive_content
from .executor import Chunk, ChunkingExecutor
from .models import (
    ChunkingTemplate,
    ChunkRule,
    LineRange,
    PredefinedSplit,
    RegexSplit,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------


@dataclass
class ValidationError:
    """A single validation failure with a retry-friendly message."""

    rule_name: str
    message: str


@dataclass
class ValidationContext:
    """Everything a validation rule might need."""

    template: ChunkingTemplate
    text: str
    lines: list[str]
    line_count: int
    chunks: list[Chunk] = field(default_factory=list)
    pattern_registry: dict[str, str] = field(default_factory=dict)


@dataclass
class ValidationResult:
    """Aggregate result of running all rules."""

    errors: list[ValidationError] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return len(self.errors) == 0

    def format_for_retry(self) -> str:
        """Format errors into a message the LLM can act on."""
        if self.passed:
            return ""
        parts = ["Your chunking template has the following problems:\n"]
        for err in self.errors:
            parts.append(f"- **{err.rule_name}**: {err.message}")
        parts.append(
            "\nPlease output a corrected ChunkingTemplate that fixes "
            "all of the above issues."
        )
        return "\n".join(parts)


# ---------------------------------------------------------------------------
# Base class
# ---------------------------------------------------------------------------


class ValidationRule(ABC):
    """Override ``name``, ``check``, and optionally ``needs_execution``."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Short identifier shown in error output."""
        ...

    @property
    def needs_execution(self) -> bool:
        """Return True if this rule requires chunks from template execution."""
        return False

    @abstractmethod
    def check(self, ctx: ValidationContext) -> list[ValidationError]:
        """Return errors (empty list = pass)."""
        ...

    # convenience helper
    def _error(self, message: str) -> ValidationError:
        return ValidationError(rule_name=self.name, message=message)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def iter_all_rules(
    template: ChunkingTemplate,
) -> list[tuple[LineRange | RegexSplit | PredefinedSplit, int]]:
    """Yield ``(rule, depth)`` for every rule node in the template tree."""
    result: list[tuple[Any, int]] = []
    for rule in template.chunks:
        result.append((rule, 0))
        _collect_children(rule, 1, result)
    return result


def _collect_children(rule: Any, depth: int, out: list) -> None:
    children = getattr(rule, "children", None)
    if children is None:
        return
    if isinstance(children, list):
        for child in children:
            out.append((child, depth))
            _collect_children(child, depth + 1, out)
    elif _is_chunk_rule(children):
        child = children.rule
        out.append((child, depth))
        _collect_children(child, depth + 1, out)


def _covered_lines(chunks: list[Chunk]) -> set[int]:
    """Return the set of 1-indexed line numbers covered by the root chunk list."""
    covered: set[int] = set()
    for chunk in chunks:
        for n in range(chunk.start_line, chunk.end_line + 1):
            covered.add(n)
    return covered


def _iter_leaf_chunks(chunks: list[Chunk]) -> list[Chunk]:
    """Return leaf chunks from a chunk forest."""
    leaves: list[Chunk] = []
    for chunk in chunks:
        if chunk.children:
            leaves.extend(_iter_leaf_chunks(chunk.children))
        else:
            leaves.append(chunk)
    return leaves


def _iter_all_chunks(chunks: list[Chunk]) -> list[Chunk]:
    """Return every chunk from a chunk forest, including parents."""
    result: list[Chunk] = []
    for chunk in chunks:
        result.append(chunk)
        if chunk.children:
            result.extend(_iter_all_chunks(chunk.children))
    return result


# ---------------------------------------------------------------------------
# Method-based type checks (work with both default and dynamic models)
# ---------------------------------------------------------------------------
# When per-rule config uses build_models(), the returned Pydantic classes are
# NOT subclasses of the default LineRange/RegexSplit/PredefinedSplit/ChunkRule.
# isinstance() silently returns False, bypassing all validation.  These helpers
# check the ``method`` attribute instead, which is present on all variants.


def _is_line_range(rule: Any) -> bool:
    return getattr(rule, "method", None) == "line_range"


def _is_regex_split(rule: Any) -> bool:
    return getattr(rule, "method", None) == "regex_split"


def _is_predefined_split(rule: Any) -> bool:
    return getattr(rule, "method", None) == "predefined_split"


def _is_chunk_rule(obj: Any) -> bool:
    """True for ChunkRule wrappers (default or dynamic) — has ``rule`` but no ``method``."""
    return hasattr(obj, "rule") and not hasattr(obj, "method")


_HEADING_PREFIX_RE = re.compile(
    r"^\s*(?:"
    r"\(?\d+(?:\.\d+)*[\.\)]?"
    r"|"
    r"\(?[A-Za-z]{1,2}\)"
    r"|"
    r"[IVXLCDMivxlcdm]+[\.\)]"
    r"|"
    r"[§•·\-]"
    r")\s*"
)
_HEADING_SENTENCE_BREAK_RE = re.compile(r"[.!?;]\s+\S")
_HEADING_PROSE_VERBS = {
    "agree",
    "agrees",
    "acknowledge",
    "acknowledges",
    "apply",
    "applies",
    "are",
    "be",
    "been",
    "being",
    "continue",
    "continues",
    "govern",
    "governs",
    "include",
    "includes",
    "including",
    "is",
    "maintain",
    "maintains",
    "means",
    "must",
    "remain",
    "remains",
    "require",
    "requires",
    "represent",
    "represents",
    "shall",
    "survive",
    "survives",
    "warrant",
    "warrants",
    "will",
}


def _strip_heading_prefix(text: str) -> str:
    """Remove a leading numbering/bullet marker before heading heuristics."""
    return _HEADING_PREFIX_RE.sub("", text, count=1).strip()


def _heading_line_issue(text: str) -> str | None:
    """Return a human-readable problem when a heading line looks like body prose."""
    stripped = text.strip()
    if not stripped:
        return "the heading line is blank"

    candidate = _strip_heading_prefix(stripped)
    if not candidate:
        return "the heading line only contains a numbering marker"

    words = re.findall(r"[A-Za-zÀ-ÖØ-öø-ÿ']+", candidate)
    lowered = [word.lower() for word in words]

    if "," in candidate:
        return "it contains comma-separated prose"
    if _HEADING_SENTENCE_BREAK_RE.search(candidate):
        return "it contains sentence-style punctuation"
    if any(word in _HEADING_PROSE_VERBS for word in lowered):
        return "it contains clause prose such as 'shall', 'means', or 'is'"
    if len(words) > 14:
        return "it is too long to look like a standalone heading"

    return None


# ---------------------------------------------------------------------------
# Static rules (no execution needed)
# ---------------------------------------------------------------------------


class NoOutOfBoundsRule(ValidationRule):
    """line_range references must fall within the document."""

    @property
    def name(self) -> str:
        return "no_out_of_bounds"

    def check(self, ctx: ValidationContext) -> list[ValidationError]:
        errors: list[ValidationError] = []
        for rule, _depth in iter_all_rules(ctx.template):
            if not _is_line_range(rule):
                continue
            if rule.start < 1:
                errors.append(
                    self._error(
                        f"line_range has start={rule.start}, but lines are "
                        f"1-indexed. The minimum valid start is 1."
                    )
                )
            if rule.start > ctx.line_count:
                errors.append(
                    self._error(
                        f"line_range has start={rule.start}, but the document "
                        f"only has {ctx.line_count} lines."
                    )
                )
            if rule.end is not None and rule.end > ctx.line_count:
                errors.append(
                    self._error(
                        f"line_range has end={rule.end}, but the document only "
                        f"has {ctx.line_count} lines. Use end={ctx.line_count} "
                        f"or omit end to select through the last line."
                    )
                )
            if rule.end is not None and rule.end < rule.start:
                errors.append(
                    self._error(
                        f"line_range has start={rule.start} > end={rule.end}. "
                        f"start must be <= end."
                    )
                )
        return errors


class RegexCompilationRule(ValidationRule):
    """Every regex_split pattern must be valid Python regex."""

    @property
    def name(self) -> str:
        return "regex_compilation"

    def check(self, ctx: ValidationContext) -> list[ValidationError]:
        errors: list[ValidationError] = []
        for rule, _depth in iter_all_rules(ctx.template):
            if not _is_regex_split(rule):
                continue
            # Shorthand references like [3] are resolved at runtime
            if rule.pattern.startswith("[") and "]" in rule.pattern:
                continue
            try:
                re.compile(rule.pattern)
            except re.error as exc:
                errors.append(
                    self._error(
                        f"regex_split pattern '{rule.pattern}' is invalid "
                        f"regex: {exc}. Fix the syntax or use a "
                        f"predefined_split instead."
                    )
                )
        return errors


class RegexMatchesSomethingRule(ValidationRule):
    """A regex_split pattern must match at least one line in the document."""

    @property
    def name(self) -> str:
        return "regex_matches_something"

    def check(self, ctx: ValidationContext) -> list[ValidationError]:
        errors: list[ValidationError] = []
        for rule, _depth in iter_all_rules(ctx.template):
            if not _is_regex_split(rule):
                continue
            if rule.pattern.startswith("[") and "]" in rule.pattern:
                continue
            try:
                compiled = re.compile(rule.pattern, re.MULTILINE)
            except re.error:
                continue  # caught by RegexCompilationRule
            if not any(compiled.search(line) for line in ctx.lines):
                errors.append(
                    self._error(
                        f"regex_split pattern '{rule.pattern}' does not match "
                        f"any line in the document. This rule will produce "
                        f"zero chunks. Fix the pattern to match actual "
                        f"content or remove the rule."
                    )
                )
        return errors


class PredefinedSplitMatchesRule(ValidationRule):
    """A predefined_split pattern must match at least one line in its scope.

    When a predefined_split is a child of a line_range, the check is scoped to
    the parent's line range.  For top-level predefined_splits the entire
    document is checked.  This catches the common case where the LLM picks a
    preset that doesn't match the document's actual numbering style.
    """

    @property
    def name(self) -> str:
        return "predefined_split_matches"

    def check(self, ctx: ValidationContext) -> list[ValidationError]:
        errors: list[ValidationError] = []
        registry = ctx.pattern_registry or PATTERN_REGISTRY
        self._check_rules(ctx.template.chunks, ctx.lines, 0, len(ctx.lines), registry, errors)
        return errors

    def _check_rules(
        self,
        rules: list,
        all_lines: list[str],
        scope_start: int,
        scope_end: int,
        registry: dict[str, str],
        errors: list[ValidationError],
    ) -> None:
        for rule in rules:
            if _is_predefined_split(rule):
                pattern_name = rule.pattern_name.value
                regex_str = registry.get(pattern_name)
                if regex_str is None:
                    continue
                try:
                    compiled = re.compile(regex_str, re.MULTILINE)
                except re.error:
                    continue
                scope_lines = all_lines[scope_start:scope_end]
                if not any(compiled.search(line) for line in scope_lines):
                    sample = [
                        line.rstrip()
                        for line in scope_lines[:10]
                        if line.strip()
                    ][:3]
                    sample_str = "; ".join(repr(s[:60]) for s in sample)
                    errors.append(
                        self._error(
                            f"predefined_split '{pattern_name}' (regex: {regex_str}) "
                            f"does not match any line in its scope "
                            f"(lines {scope_start + 1}-{scope_end}). "
                            f"Sample lines: {sample_str}. "
                            f"Use regex_split with a custom pattern that matches "
                            f"the actual structure, or use line_range children instead."
                        )
                    )

            # Recurse into children with narrowed scope
            children = getattr(rule, "children", None)
            if children is None:
                continue

            # Determine child scope from parent line_range
            child_start = scope_start
            child_end = scope_end
            if _is_line_range(rule):
                child_start = max(rule.start - 1, 0)
                child_end = min(rule.end, len(all_lines)) if rule.end is not None else len(all_lines)

            if isinstance(children, list):
                self._check_rules(children, all_lines, child_start, child_end, registry, errors)
            elif _is_chunk_rule(children):
                self._check_rules([children.rule], all_lines, child_start, child_end, registry, errors)


class OverlappingLineRangesRule(ValidationRule):
    """Top-level line_range rules must not overlap."""

    @property
    def name(self) -> str:
        return "no_overlapping_line_ranges"

    def check(self, ctx: ValidationContext) -> list[ValidationError]:
        ranges: list[tuple[int, int, int]] = []  # (start, end, rule_index)
        for i, rule in enumerate(ctx.template.chunks):
            if _is_line_range(rule):
                end = rule.end if rule.end is not None else ctx.line_count
                ranges.append((rule.start, end, i))

        if len(ranges) < 2:
            return []

        ranges.sort(key=lambda r: r[0])
        errors: list[ValidationError] = []
        for i in range(len(ranges) - 1):
            a_start, a_end, a_idx = ranges[i]
            b_start, b_end, b_idx = ranges[i + 1]
            if a_end >= b_start:
                overlap_start = b_start
                overlap_end = min(a_end, b_end)
                errors.append(
                    self._error(
                        f"Top-level rules {a_idx} (lines {a_start}-{a_end}) "
                        f"and {b_idx} (lines {b_start}-{b_end}) overlap at "
                        f"lines {overlap_start}-{overlap_end}. Adjust the "
                        f"ranges so they don't share lines."
                    )
                )
        return errors


class LineRangesInOrderRule(ValidationRule):
    """Top-level line_range rules should appear in document order."""

    @property
    def name(self) -> str:
        return "line_ranges_in_order"

    def check(self, ctx: ValidationContext) -> list[ValidationError]:
        ranges: list[tuple[int, int]] = []  # (start, position_in_chunks_list)
        for i, rule in enumerate(ctx.template.chunks):
            if _is_line_range(rule):
                ranges.append((rule.start, i))

        if len(ranges) < 2:
            return []

        errors: list[ValidationError] = []
        for i in range(len(ranges) - 1):
            curr_start, curr_idx = ranges[i]
            next_start, next_idx = ranges[i + 1]
            if curr_start > next_start:
                errors.append(
                    self._error(
                        f"Top-level rule {curr_idx} starts at line "
                        f"{curr_start} but the following rule {next_idx} "
                        f"starts at line {next_start}. Reorder the rules "
                        f"to follow document order (earlier lines first)."
                    )
                )
        return errors


class NoDuplicateRulesRule(ValidationRule):
    """No two sibling top-level rules should be identical."""

    @property
    def name(self) -> str:
        return "no_duplicate_rules"

    def check(self, ctx: ValidationContext) -> list[ValidationError]:
        seen: dict[str, int] = {}
        errors: list[ValidationError] = []
        for i, rule in enumerate(ctx.template.chunks):
            key = self._rule_key(rule)
            if key in seen:
                errors.append(
                    self._error(
                        f"Top-level rule {i} is a duplicate of rule "
                        f"{seen[key]}: both use {key}. Remove the duplicate."
                    )
                )
            else:
                seen[key] = i
        return errors

    @staticmethod
    def _rule_key(rule: LineRange | RegexSplit | PredefinedSplit) -> str:
        if _is_line_range(rule):
            return f"line_range({rule.start},{rule.end})"
        if _is_regex_split(rule):
            return f"regex_split({rule.pattern})"
        if _is_predefined_split(rule):
            return f"predefined_split({rule.pattern_name.value})"
        return repr(rule)


class RedundantChunkTypeRule(ValidationRule):
    """Auto-fix redundant chunk_type on children when parent already sets it.

    Instead of rejecting the template, silently strip redundant chunk_type
    from child rules before execution.  The child inherits the parent's type
    anyway — this is a no-op optimization.
    """

    @property
    def name(self) -> str:
        return "redundant_chunk_type"

    def check(self, ctx: ValidationContext) -> list[ValidationError]:
        self._fix_rule_tree(ctx.template.chunks, None)
        return []

    def _fix_rule_tree(
        self,
        rules: list,
        parent_chunk_type: str | None,
    ) -> None:
        """Recursively strip redundant chunk_type from child rules."""
        for rule in rules:
            rule_chunk_type = getattr(rule, "chunk_type", None)
            if rule_chunk_type is not None:
                rule_type_value = rule_chunk_type.value
                if parent_chunk_type is not None and rule_type_value == parent_chunk_type:
                    logger.info(
                        "Auto-fixed redundant chunk_type '%s' on child rule "
                        "(inherited from parent)",
                        rule_type_value,
                    )
                    rule.chunk_type = None
                    effective_type = parent_chunk_type
                else:
                    effective_type = rule_type_value
            else:
                effective_type = parent_chunk_type

            children = getattr(rule, "children", None)
            if children is not None:
                if isinstance(children, list):
                    self._fix_rule_tree(children, effective_type)
                elif hasattr(children, "rule"):
                    self._fix_rule_tree([children.rule], effective_type)


class InferStandaloneHeadingLinesRule(ValidationRule):
    """Auto-fill heading_lines when a line_range reserves standalone heading rows."""

    @property
    def name(self) -> str:
        return "infer_heading_lines"

    def check(self, ctx: ValidationContext) -> list[ValidationError]:
        self._fix_rule_tree(ctx.template.chunks, ctx.lines)
        return []

    def _fix_rule_tree(self, rules: list, lines: list[str]) -> None:
        for rule in rules:
            if _is_line_range(rule):
                self._maybe_infer_heading_lines(rule, lines)

            children = self._direct_child_rules(rule)
            if children:
                self._fix_rule_tree(children, lines)

    def _maybe_infer_heading_lines(self, rule: Any, lines: list[str]) -> None:
        if getattr(rule, "heading_lines", None):
            return

        child_rules = self._direct_child_rules(rule)
        if not child_rules or not all(_is_line_range(child) for child in child_rules):
            return

        first_child_start = min(child.start for child in child_rules)
        if first_child_start <= rule.start:
            return

        heading_line_count = first_child_start - rule.start
        candidate_lines = lines[rule.start - 1 : first_child_start - 1]
        if len(candidate_lines) != heading_line_count:
            return

        if any(_heading_line_issue(line) is not None for line in candidate_lines):
            return

        rule.heading_lines = heading_line_count
        logger.info(
            "Auto-inferred heading_lines=%d for line_range %s-%s",
            heading_line_count,
            rule.start,
            rule.end,
        )

    def _direct_child_rules(self, rule: Any) -> list[Any]:
        children = getattr(rule, "children", None)
        if children is None:
            return []
        if isinstance(children, list):
            return list(children)
        if _is_chunk_rule(children):
            return [children.rule]
        return []


class HeadingLinesStandaloneRule(ValidationRule):
    """heading_lines should only be used when the heading is on its own line."""

    @property
    def name(self) -> str:
        return "heading_lines_standalone"

    @property
    def needs_execution(self) -> bool:
        return True

    def check(self, ctx: ValidationContext) -> list[ValidationError]:
        errors: list[ValidationError] = []
        for chunk in _iter_all_chunks(ctx.chunks):
            heading_line_count = chunk.heading_line_count or 0
            if heading_line_count <= 0:
                continue

            lines = chunk.content.split("\n")
            for index, heading_line in enumerate(lines[:heading_line_count], start=1):
                issue = _heading_line_issue(heading_line)
                if issue is None:
                    continue

                preview = heading_line.strip()
                if len(preview) > 120:
                    preview = preview[:117] + "..."

                errors.append(
                    self._error(
                        f"Chunk at lines {chunk.start_line}-{chunk.end_line} uses "
                        f"heading_lines={heading_line_count}, but heading line {index} "
                        f"('{preview}') does not look like a standalone heading: {issue}. "
                        f"Only use heading_lines when the heading is on its own line. "
                        f"If the clause body starts on the same line, keep that line in the body."
                    )
                )
                break

        return errors


# ---------------------------------------------------------------------------
# Dynamic rules (need chunks from execution)
# ---------------------------------------------------------------------------


class TotalLineCoverageRule(ValidationRule):
    """Chunks should cover a minimum share of document lines."""

    def __init__(self, min_coverage: float = 0.75):
        self.min_coverage = min_coverage

    @property
    def name(self) -> str:
        return "total_line_coverage"

    @property
    def needs_execution(self) -> bool:
        return True

    def check(self, ctx: ValidationContext) -> list[ValidationError]:
        if ctx.line_count == 0:
            return []
        covered = _covered_lines(ctx.chunks)
        ratio = len(covered) / ctx.line_count
        if ratio < self.min_coverage:
            pct = int(ratio * 100)
            target = int(self.min_coverage * 100)
            return [
                self._error(
                    f"Only {pct}% of document lines are covered by chunks "
                    f"(minimum: {target}%). {len(covered)} of "
                    f"{ctx.line_count} lines are covered. Make sure your "
                    f"top-level rules span the entire document."
                )
            ]
        return []


class NoOrphanedLinesRule(ValidationRule):
    """Flag contiguous runs of uncovered lines that exceed a threshold."""

    def __init__(self, max_gap: int = 20):
        self.max_gap = max_gap

    @property
    def name(self) -> str:
        return "no_orphaned_lines"

    @property
    def needs_execution(self) -> bool:
        return True

    def check(self, ctx: ValidationContext) -> list[ValidationError]:
        if ctx.line_count == 0:
            return []
        covered = _covered_lines(ctx.chunks)
        errors: list[ValidationError] = []
        gap_start: int | None = None
        gap_len = 0

        for line_no in range(1, ctx.line_count + 1):
            if line_no not in covered:
                if gap_start is None:
                    gap_start = line_no
                gap_len += 1
            else:
                if gap_start is not None and gap_len > self.max_gap:
                    gap_end = gap_start + gap_len - 1
                    errors.append(
                        self._error(
                            f"Lines {gap_start}-{gap_end} ({gap_len} lines) "
                            f"are not covered by any chunk. Add a rule to "
                            f"cover this section."
                        )
                    )
                gap_start = None
                gap_len = 0

        # trailing gap
        if gap_start is not None and gap_len > self.max_gap:
            gap_end = gap_start + gap_len - 1
            errors.append(
                self._error(
                    f"Lines {gap_start}-{gap_end} ({gap_len} lines) at "
                    f"the end of the document are not covered. Extend "
                    f"your rules to cover the full document."
                )
            )
        return errors


class EmptyChunkDetectionRule(ValidationRule):
    """No chunk should produce blank or punctuation-only content."""

    @property
    def name(self) -> str:
        return "no_empty_chunks"

    @property
    def needs_execution(self) -> bool:
        return True

    def check(self, ctx: ValidationContext) -> list[ValidationError]:
        errors: list[ValidationError] = []
        for chunk in ctx.chunks:
            if not has_substantive_content(chunk.content):
                errors.append(
                    self._error(
                        f"Chunk at lines {chunk.start_line}-{chunk.end_line} "
                        f"(rule: {chunk.rule_type}, pattern: "
                        f"{chunk.pattern_used}) produced non-substantive "
                        f"content (blank or punctuation-only). Remove or "
                        f"adjust this rule."
                    )
                )
        return errors


class MinimumChunkCountRule(ValidationRule):
    """Documents above a size threshold must produce multiple chunks."""

    def __init__(
        self,
        min_lines_for_check: int = 20,
        min_chunks: int = 2,
    ):
        self.min_lines_for_check = min_lines_for_check
        self.min_chunks = min_chunks

    @property
    def name(self) -> str:
        return "minimum_chunk_count"

    @property
    def needs_execution(self) -> bool:
        return True

    def check(self, ctx: ValidationContext) -> list[ValidationError]:
        if ctx.line_count < self.min_lines_for_check:
            return []
        top_level_count = len(ctx.chunks)
        if top_level_count < self.min_chunks:
            return [
                self._error(
                    f"The document has {ctx.line_count} lines but your "
                    f"template only produces {top_level_count} top-level "
                    f"chunk(s). A document this size should be split into "
                    f"at least {self.min_chunks} chunks. Use regex_split "
                    f"or multiple line_range rules to divide the document."
                )
            ]
        return []


class MaximumLeafChunkSizeRule(ValidationRule):
    """All leaf chunks must fit within the configured maximum character budget."""

    def __init__(self, max_chars: int):
        self.max_chars = max_chars

    @property
    def name(self) -> str:
        return "maximum_leaf_chunk_size"

    @property
    def needs_execution(self) -> bool:
        return True

    def check(self, ctx: ValidationContext) -> list[ValidationError]:
        errors: list[ValidationError] = []
        for chunk in _iter_leaf_chunks(ctx.chunks):
            size = len(chunk.content)
            if size <= self.max_chars:
                continue
            hint = "Split it further into smaller meaningful parts."
            if chunk.rule_type == "predefined_split":
                hint = (
                    f"The predefined_split '{chunk.pattern_used}' did not "
                    f"split this section into small enough pieces. Use "
                    f"regex_split with a custom pattern that matches the "
                    f"actual structure, or use line_range children to "
                    f"manually carve the section."
                )
            elif chunk.rule_type == "line_range" and chunk.pattern_used:
                hint = (
                    f"This line_range chunk is too large. Add children "
                    f"rules (regex_split, predefined_split, or nested "
                    f"line_range) to split it into smaller parts."
                )
            errors.append(
                self._error(
                    f"Leaf chunk at lines {chunk.start_line}-{chunk.end_line} "
                    f"({size} chars, rule: {chunk.rule_type}, pattern: "
                    f"{chunk.pattern_used}) exceeds the maximum of "
                    f"{self.max_chars} chars. {hint}"
                )
            )
        return errors


# ---------------------------------------------------------------------------
# Default rule set & Validator
# ---------------------------------------------------------------------------
DEFAULT_RULES: list[ValidationRule] = [
    # --- static (checked before execution) ---
    NoOutOfBoundsRule(),
    RegexCompilationRule(),
    RegexMatchesSomethingRule(),
    PredefinedSplitMatchesRule(),
    OverlappingLineRangesRule(),
    LineRangesInOrderRule(),
    NoDuplicateRulesRule(),
    RedundantChunkTypeRule(),
    InferStandaloneHeadingLinesRule(),
    # --- dynamic (checked after execution) ---
    HeadingLinesStandaloneRule(),
    EmptyChunkDetectionRule(),
    MinimumChunkCountRule(),
    TotalLineCoverageRule(),
    NoOrphanedLinesRule(),
]


class Validator:
    """Runs validation rules against a template + document pair.

    Usage::

        v = Validator()                    # default rules
        v = Validator(rules=[MyRule()])     # custom rules
        result = v.validate(template, text)
        if not result.passed:
            print(result.format_for_retry())
    """

    def __init__(
        self,
        rules: list[ValidationRule] | None = None,
        pattern_registry: dict[str, str] | None = None,
    ) -> None:
        self.rules = rules if rules is not None else list(DEFAULT_RULES)
        self._pattern_registry = pattern_registry

    def validate(
        self,
        template: ChunkingTemplate,
        text: str,
        regex_registry: Any = None,
    ) -> ValidationResult:
        lines = text.split("\n")
        line_count = len(lines)

        # Phase 1 — static checks (template only, no execution)
        ctx = ValidationContext(
            template=template,
            text=text,
            lines=lines,
            line_count=line_count,
            pattern_registry=self._pattern_registry or PATTERN_REGISTRY,
        )

        all_errors: list[ValidationError] = []
        for rule in self.rules:
            if rule.needs_execution:
                continue
            try:
                all_errors.extend(rule.check(ctx))
            except Exception as exc:
                all_errors.append(
                    ValidationError(rule_name=rule.name, message=str(exc))
                )

        # If a regex won't even compile, execution will crash — skip phase 2.
        has_fatal = any(
            e.rule_name == "regex_compilation" for e in all_errors
        )
        if has_fatal:
            return ValidationResult(errors=all_errors)

        # Phase 2 — execute template and run dynamic checks
        try:
            executor = ChunkingExecutor(
                template,
                regex_registry=regex_registry,
                pattern_registry=self._pattern_registry,
                filter_non_substantive=False,
            )
            chunks = executor.execute(text)
        except Exception as exc:
            all_errors.append(
                ValidationError(
                    rule_name="execution_failed",
                    message=(
                        f"Template failed to execute: {exc}. "
                        f"Fix the template so it can run against the document."
                    ),
                )
            )
            return ValidationResult(errors=all_errors)

        ctx = ValidationContext(
            template=template,
            text=text,
            lines=lines,
            line_count=line_count,
            chunks=chunks,
        )

        for rule in self.rules:
            if not rule.needs_execution:
                continue
            try:
                all_errors.extend(rule.check(ctx))
            except Exception as exc:
                all_errors.append(
                    ValidationError(rule_name=rule.name, message=str(exc))
                )

        return ValidationResult(errors=all_errors)
