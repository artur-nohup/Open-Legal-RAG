"""Build system prompts and annotate documents for the agentic chunker."""

from __future__ import annotations

from ..core.config import PROMPT, build_prompt_with_custom_entries


def build_system_prompt(
    learned_presets: list[dict] | None = None,
    custom_chunk_types: list[dict] | None = None,
    custom_presets: list[dict] | None = None,
) -> str:
    """Build the full system prompt with optional learned patterns appended.

    Args:
        learned_presets: Optional list of learned preset dicts, each with keys:
            - "number": int, the reference number for the pattern
            - "pattern": str, the regex pattern
            - "usage_count": int, how many times the pattern has been used
        custom_chunk_types: Optional list of custom chunk type dicts from per-rule config.
        custom_presets: Optional list of custom preset dicts from per-rule config.

    Returns:
        The complete system prompt string.
    """
    if custom_chunk_types or custom_presets:
        prompt = build_prompt_with_custom_entries(custom_chunk_types, custom_presets)
    else:
        prompt = PROMPT

    if learned_presets:
        lines = [
            f"- [{p['number']}] {p['pattern']} (used {p['usage_count']}x)"
            for p in learned_presets
        ]
        learned_section = (
            "\n\n## Learned patterns (use by number in regex_split pattern field)\n"
            + "\n".join(lines)
        )
        prompt += learned_section

    return prompt


def annotate_document(text: str) -> str:
    """Add line numbers and a metadata header to document text.

    The header tells the model the total line count so it can produce
    line_range rules that stay within bounds and cover the full document.

    Args:
        text: Raw document text.

    Returns:
        Metadata header followed by the line-numbered document.
    """
    lines = text.split("\n")
    line_count = len(lines)

    # Find first / last non-empty lines for orientation
    first_non_empty = next(
        (i + 1 for i, l in enumerate(lines) if l.strip()), 1
    )
    last_non_empty = next(
        (line_count - i for i, l in enumerate(reversed(lines)) if l.strip()),
        line_count,
    )

    header = (
        f"Document: {line_count} lines "
        f"(first non-empty: [{first_non_empty}], "
        f"last non-empty: [{last_non_empty}]).\n"
        f"Your template MUST cover lines [1] through [{line_count}].\n\n"
    )

    numbered_lines = [f"[{i + 1}] {line}" for i, line in enumerate(lines)]
    return header + "\n".join(numbered_lines)


def build_rechunk_prompt(max_chars: int) -> str:
    """Build the extra system prompt used for recursive rechunking."""
    return (
        "You are recursively refining one oversized chunk from an earlier chunking pass.\n"
        "Use the same ChunkingTemplate tools as before: line_range, regex_split, "
        "predefined_split, and nested children.\n"
        "Focus only on this chunk excerpt. Split it into meaningful smaller parts that "
        f"all fit within {max_chars} characters at the leaf level.\n"
        "Prefer the smallest number of semantically coherent chunks that satisfies the "
        "size limit.\n"
        "If validation feedback says some resulting chunks are still too large, revise "
        "the template rather than repeating the same split.\n"
        "Preserve the existing semantic type unless a narrower type is clearly justified."
    )


def build_rechunk_user_message(
    text: str,
    *,
    max_chars: int,
    chunk_type: str | None,
    hierarchy_path: str,
) -> str:
    """Build the dynamic user message for recursive rechunking."""
    type_label = chunk_type or "unspecified"
    header = (
        f"Recursive rechunk target: hierarchy_path={hierarchy_path}, "
        f"current_chunk_type={type_label}, max_leaf_chars={max_chars}.\n"
        "Create a ChunkingTemplate for this excerpt only. Line numbers below start at 1 "
        "for this excerpt.\n\n"
    )
    return header + annotate_document(text)
