"""Helpers for robust fragment boundary matching."""

from __future__ import annotations

import unicodedata


def _normalize_with_index_map(text: str) -> tuple[str, list[int]]:
    normalized_chars: list[str] = []
    index_map: list[int] = []
    last_was_space = False

    for index, char in enumerate(text):
        is_control = unicodedata.category(char).startswith("C")
        if char.isspace() or is_control:
            if not last_was_space:
                normalized_chars.append(" ")
                index_map.append(index)
                last_was_space = True
            continue

        normalized_chars.append(char)
        index_map.append(index)
        last_was_space = False

    return "".join(normalized_chars), index_map


def resolve_boundary_positions(text: str, boundaries: list[str]) -> list[int]:
    """Resolve fragment boundaries to original-text offsets using normalized matching."""
    normalized_text, index_map = _normalize_with_index_map(text)
    positions: list[int] = []

    for index, boundary in enumerate(boundaries, start=1):
        normalized_boundary, _ = _normalize_with_index_map(boundary)
        if not normalized_boundary.strip():
            raise ValueError(f"boundary {index} is empty")

        matches: list[int] = []
        search_start = 0
        while True:
            found = normalized_text.find(normalized_boundary, search_start)
            if found == -1:
                break
            matches.append(found)
            search_start = found + 1

        if len(matches) != 1:
            raise ValueError(
                f"boundary {index} must appear exactly once in the line, "
                f"but {boundary!r} does not"
            )

        position = index_map[matches[0]]
        if positions and position <= positions[-1]:
            raise ValueError("boundaries must be strictly ordered")
        positions.append(position)

    return positions
