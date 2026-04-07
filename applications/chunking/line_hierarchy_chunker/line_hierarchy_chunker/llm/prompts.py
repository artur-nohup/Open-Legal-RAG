"""Prompt builders for line-level and fragment-level discovery."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python < 3.11
    import tomli as tomllib


def _default_catalog_path() -> Path:
    return (
        Path(__file__).resolve().parents[3]
        / "agentic_chunker"
        / "core"
        / "chunker.toml"
    )


@lru_cache(maxsize=4)
def load_hierarchy_catalog(catalog_path: str | None = None) -> str:
    """Load a concise hierarchy catalogue from the current regex template file."""
    path = Path(catalog_path) if catalog_path else _default_catalog_path()

    lines: list[str] = []
    if path.exists():
        with open(path, "rb") as handle:
            data = tomllib.load(handle)
        for name, preset in data.get("presets", {}).items():
            description = " ".join(str(preset.get("description", "")).split())
            if description:
                lines.append(f"- {name}: {description}")

    lines.extend(
        [
            "- UNNUMBERED_HEADING: standalone heading lines without numbering",
            "- PARAGRAPH_BLOCK: plain paragraphs separated by blank lines",
        ]
    )
    return "\n".join(lines)


@lru_cache(maxsize=4)
def load_default_chunk_types(catalog_path: str | None = None) -> dict[str, str]:
    """Load the default chunk type descriptions from the agentic chunker TOML."""
    path = Path(catalog_path) if catalog_path else _default_catalog_path()

    chunk_types: dict[str, str] = {}
    if path.exists():
        with open(path, "rb") as handle:
            data = tomllib.load(handle)
        for name, definition in data.get("chunk_types", {}).items():
            description = " ".join(str(definition.get("description", "")).split())
            if description:
                chunk_types[name] = description
    return chunk_types


def build_chunk_type_catalog(
    *,
    catalog_path: str | None = None,
    custom_chunk_types: list[dict] | None = None,
) -> str:
    """Build a merged chunk-type list for the prompt."""
    if custom_chunk_types:
        merged = {
            str(chunk_type["name"]): " ".join(
                str(chunk_type.get("description", "")).split()
            )
            for chunk_type in custom_chunk_types
        }
        merged.setdefault("REST", load_default_chunk_types(catalog_path).get("REST", "Default catch-all type."))
    else:
        merged = dict(load_default_chunk_types(catalog_path))
    return "\n".join(
        f"- {name}: {description}" for name, description in merged.items()
    )


def annotate_scope(text: str) -> str:
    """Annotate a scope with local line numbers."""
    lines = text.split("\n")
    numbered = [f"[{index}] {line}" for index, line in enumerate(lines, start=1)]
    return "\n".join(numbered)


def build_line_level_system_prompt(
    *,
    catalog_path: str | None = None,
    custom_chunk_types: list[dict] | None = None,
    additional_prompt: str | None = None,
    current_chunk_type: str | None = None,
) -> str:
    """Build the system prompt for the next-level line detector."""
    catalog = load_hierarchy_catalog(catalog_path)
    chunk_type_catalog = build_chunk_type_catalog(
        catalog_path=catalog_path,
        custom_chunk_types=custom_chunk_types,
    )
    extra = ""
    if additional_prompt:
        extra = f"\n\nAdditional task instructions:\n{additional_prompt.strip()}"
    return (
        "You are a document hierarchy detector.\n"
        "Your job is to identify only the NEXT child level inside the current scope.\n"
        "Do not jump multiple levels at once.\n\n"
        "Possible hierarchy markers in these documents include:\n"
        f"{catalog}\n\n"
        "Available semantic chunk types:\n"
        f"{chunk_type_catalog}\n\n"
        "Rules:\n"
        "- Use only the local line numbers shown in the current scope.\n"
        "- Choose the largest coherent structural layer first. If sections contain sub-clauses, split on sections now.\n"
        "- Cover every local line from 1 through the last line with contiguous, ordered, non-overlapping segments.\n"
        "- If lead-in text exists before the first explicit marker, keep that lead-in as its own first segment.\n"
        "- If no meaningful further line-based split exists, return should_split=false and an empty segments list.\n"
        "- Prefer real structural boundaries over arbitrary size balancing.\n"
        "- Headings without numbers and paragraph blocks are valid levels when no stronger marker exists.\n"
        f"- The inherited chunk_type for this scope is {current_chunk_type or 'none'}. Child segments inherit it unless you explicitly change it.\n"
        "- Only use chunk_type values from the available semantic chunk types list.\n"
        "- Keep labels short."
        f"{extra}"
    )


def build_line_level_user_message(
    text: str,
    *,
    depth: int,
    global_start_line: int,
    global_end_line: int,
    token_estimate: int,
    current_chunk_type: str | None = None,
    stop_chunk_types: set[str] | None = None,
) -> str:
    """Build the user prompt for line-level scope discovery."""
    line_count = len(text.split("\n"))
    non_recursive = ", ".join(sorted(stop_chunk_types or set())) or "(none)"
    return (
        f"Scope depth: {depth}\n"
        f"Global lines: {global_start_line}-{global_end_line}\n"
        f"Local lines: 1-{line_count}\n"
        f"Estimated tokens: {token_estimate}\n"
        f"Inherited chunk_type: {current_chunk_type or 'none'}\n"
        f"Non-recursive chunk types: {non_recursive}\n\n"
        "Find only the next hierarchy level inside this scope.\n\n"
        f"{annotate_scope(text)}"
    )


def build_fragment_system_prompt(catalog_path: str | None = None) -> str:
    """Build the system prompt for single-line fragment splitting."""
    catalog = load_hierarchy_catalog(catalog_path)
    return (
        "You are splitting one long single-line chunk into smaller semantic fragments.\n"
        "Use exact text boundaries only. Each returned boundary starts a new fragment.\n\n"
        "Common structures still visible inside long lines can include:\n"
        f"{catalog}\n\n"
        "Rules:\n"
        "- Copy each boundary verbatim from the line.\n"
        "- Each boundary must appear exactly once inside the current line.\n"
        "- Keep boundaries in document order.\n"
        "- Use the fewest fragments that still create meaningful sub-parts.\n"
        "- If the line cannot be split cleanly, return should_split=false."
    )


def build_fragment_user_message(
    text: str,
    *,
    line_number: int,
    token_estimate: int,
    split_threshold_tokens: int,
) -> str:
    """Build the user prompt for fragment splitting."""
    return (
        f"Global line: {line_number}\n"
        f"Estimated tokens: {token_estimate}\n"
        f"Split threshold tokens: {split_threshold_tokens}\n\n"
        "Split this single line only if you can identify clean semantic boundaries.\n\n"
        f"{text}"
    )
