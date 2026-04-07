"""Load chunker config from TOML. Builds enums, registries, and prompt at import time."""

from __future__ import annotations

import tomllib
from enum import Enum
from pathlib import Path

_TOML_PATH = Path(__file__).parent / "chunker.toml"

with open(_TOML_PATH, "rb") as f:
    _cfg = tomllib.load(f)

# REST is always present as a catch-all type (never has subchunks).
_REST_NAME = "REST"
_REST_DESC = _cfg["chunk_types"][_REST_NAME]["description"]

# --- Pattern registry: name -> regex ---
PATTERN_REGISTRY: dict[str, str] = {
    name: preset["regex"] for name, preset in _cfg["presets"].items()
}

# --- Chunk type registry: name -> description ---
CHUNK_TYPE_REGISTRY: dict[str, str] = {
    name: ct["description"] for name, ct in _cfg.get("chunk_types", {}).items()
}

# --- Dynamic enum for predefined patterns ---
PredefinedPattern = Enum(
    "PredefinedPattern",
    {name: name for name in _cfg["presets"]},
    type=str,
)
PredefinedPattern.__doc__ = "Predefined regex pattern name. Use with predefined_split."

# --- Dynamic enum for chunk types ---
ChunkType = Enum(
    "ChunkType",
    {name: name for name in _cfg.get("chunk_types", {})},
    type=str,
)
ChunkType.__doc__ = "Semantic chunk type. Assigned to chunks to categorize their purpose."

# --- Prompt with presets and chunk types injected ---
def _format_preset_line(name: str, preset: dict[str, str]) -> str:
    """Render one preset entry for the LLM prompt, including its regex."""
    return f"- {name}: {preset['description']} Regex: `{preset['regex']}`"


_preset_lines = [
    _format_preset_line(name, preset) for name, preset in _cfg["presets"].items()
]
_chunk_type_lines = [
    f"- {name}: {ct['description']}" for name, ct in _cfg.get("chunk_types", {}).items()
]
PROMPT = _cfg["prompt"]["template"].format(
    presets="\n".join(_preset_lines),
    chunk_types="\n".join(_chunk_type_lines) if _chunk_type_lines else "(none defined)",
).strip()


def get_regex(pattern: PredefinedPattern) -> str:
    """Resolve a PredefinedPattern enum to its actual regex string."""
    return PATTERN_REGISTRY[pattern.value]


def get_chunk_type_description(chunk_type: ChunkType) -> str:
    """Resolve a ChunkType enum to its description string."""
    return CHUNK_TYPE_REGISTRY[chunk_type.value]


def is_valid_chunk_type(type_name: str) -> bool:
    """Check if a chunk type name is valid (defined in config)."""
    return type_name in CHUNK_TYPE_REGISTRY


# ---------------------------------------------------------------------------
# Per-rule customisation helpers
# ---------------------------------------------------------------------------


def extend_enums(
    custom_chunk_types: list[dict] | None = None,
    custom_presets: list[dict] | None = None,
) -> tuple:
    """Return (ExtendedChunkType, ExtendedPredefinedPattern) enums that include
    custom entries alongside the defaults.

    Each custom_chunk_type dict must have ``name`` and ``description``.
    Each custom_preset dict must have ``name``, ``description``, and ``regex``.

    Returns the default enums unchanged when no customisation is provided.
    """
    if not custom_chunk_types and not custom_presets:
        return ChunkType, PredefinedPattern

    # --- chunk types: REPLACE when custom provided, CLAUSE always included ---
    if custom_chunk_types:
        ct_members = {ct["name"]: ct["name"] for ct in custom_chunk_types}
    else:
        ct_members = {name: name for name in _cfg.get("chunk_types", {})}
    ct_members.setdefault(_REST_NAME, _REST_NAME)
    extended_ct = Enum("ChunkType", ct_members, type=str)
    extended_ct.__doc__ = ChunkType.__doc__

    # --- predefined patterns ---
    pp_members = {name: name for name in _cfg["presets"]}
    for p in custom_presets or []:
        pp_members[p["name"]] = p["name"]
    extended_pp = Enum("PredefinedPattern", pp_members, type=str)
    extended_pp.__doc__ = PredefinedPattern.__doc__

    return extended_ct, extended_pp


def build_merged_pattern_registry(
    custom_presets: list[dict] | None = None,
) -> dict[str, str]:
    """Return a pattern registry (name -> regex) with custom presets merged in."""
    if not custom_presets:
        return PATTERN_REGISTRY
    merged = dict(PATTERN_REGISTRY)
    for p in custom_presets:
        merged[p["name"]] = p["regex"]
    return merged


def build_prompt_with_custom_entries(
    custom_chunk_types: list[dict] | None = None,
    custom_presets: list[dict] | None = None,
) -> str:
    """Rebuild the base prompt from the TOML template with custom entries injected."""
    preset_lines = list(_preset_lines)
    for p in custom_presets or []:
        preset_lines.append(_format_preset_line(p["name"], p))

    # Chunk types: REPLACE when custom provided, CLAUSE always included
    if custom_chunk_types:
        chunk_type_lines = [f"- {ct['name']}: {ct['description']}" for ct in custom_chunk_types]
        if not any(ct["name"] == _REST_NAME for ct in custom_chunk_types):
            chunk_type_lines.append(f"- {_REST_NAME}: {_REST_DESC}")
    else:
        chunk_type_lines = list(_chunk_type_lines)

    return _cfg["prompt"]["template"].format(
        presets="\n".join(preset_lines),
        chunk_types="\n".join(chunk_type_lines) if chunk_type_lines else "(none defined)",
    ).strip()
