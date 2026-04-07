"""Helpers for deciding whether a chunk contains meaningful text."""

from __future__ import annotations


def substantive_char_count(text: str | None) -> int:
    """Count letters and digits, ignoring whitespace and punctuation."""
    if not text:
        return 0
    return sum(1 for char in text if char.isalnum())


def has_substantive_content(text: str | None, *, min_chars: int = 1) -> bool:
    """True when the text contains at least ``min_chars`` letters or digits."""
    return substantive_char_count(text) >= min_chars
