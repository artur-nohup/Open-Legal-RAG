"""Fuzzy matching, company variant derivation, overlap resolution, and replacement.

Ported from the original anonymizer repository production branch processor.py.
"""

import logging
import re

from fuzzywuzzy import fuzz

from .text_utils import normalize_text

logger = logging.getLogger(__name__)

# Default fuzzy-match threshold (0-100, 100 = exact only)
DEFAULT_FUZZY_THRESHOLD = 85

# Corporate suffixes to strip when deriving company variants
_CORPORATE_SUFFIX_RE = re.compile(
    r"\b("
    r"ag|gmbh|inc\.?|ltd\.?|limited|llc|plc|"
    r"s\.a\.|s\.r\.o\.|s\.r\.l\.|s\.à\s*r\.l\.|"
    r"k\.s\.|sarl|bv|kg|ohg|se|co\.|company"
    r")\b\.?",
    re.IGNORECASE,
)


def create_replacement_pattern(entity_text: str, is_acronym: bool) -> str:
    """Create a Unicode-aware regex pattern for safe replacement.

    Handles typographic variants (curly quotes, en/em dashes, NBSP)
    so entities with different formatting still match.
    """
    if not entity_text:
        return ""
    if is_acronym and len(entity_text) <= 3 and entity_text.isupper():
        return r"\b" + re.escape(entity_text) + r"\b"

    parts: list[str] = []
    for ch in entity_text:
        if ch in ("'", "\u2018", "\u2019", "\u02bc"):
            parts.append("[\u2018\u2019\u02bc']")
        elif ch in ('"', "\u201c", "\u201d"):
            parts.append('[\u201c\u201d"]')
        elif ch in ("-", "\u2013", "\u2014"):
            parts.append("[-\u2013\u2014]")
        elif ch in (" ", "\xa0"):
            parts.append(r"[^\S\n]+")  # horizontal whitespace only (no newlines)
        else:
            parts.append(re.escape(ch))
    return "".join(parts)


def derive_company_variants(name: str) -> list[str]:
    """Derive common company-name variants to catch additional references.

    For example, from "Acme GmbH" derives ["Acme", "Acme Group", "the Acme Group"].
    """
    if not name:
        return []

    base = _CORPORATE_SUFFIX_RE.sub("", name).strip()
    base = re.sub(r"\s+", " ", base)

    variants: list[str] = []
    if base and base.lower() != name.lower():
        variants.append(base)
    if base:
        variants.append(f"{base} Group")
        variants.append(f"the {base} Group")

    # Deduplicate while preserving order
    seen: set[str] = set()
    out: list[str] = []
    for v in variants:
        if v.lower() not in seen:
            seen.add(v.lower())
            out.append(v)
    return out


def find_all_matches(
    text: str,
    entity_text: str,
    is_acronym: bool = False,
    fuzzy_threshold: int = DEFAULT_FUZZY_THRESHOLD,
) -> list[tuple[int, int, str]]:
    """Find all occurrences of entity_text in text.

    First tries exact (Unicode-aware) regex matching.
    Falls back to fuzzy matching (sliding window) if no exact matches found
    and threshold < 100.

    Returns list of (start, end, matched_text) tuples.
    """
    matches: list[tuple[int, int, str]] = []

    # Exact matching with Unicode-aware pattern
    pattern = create_replacement_pattern(entity_text, is_acronym)
    if pattern:
        try:
            for m in re.finditer(pattern, text, re.IGNORECASE):
                matches.append((m.start(), m.end(), m.group()))
        except re.error:
            logger.debug("Regex error for pattern of '%s'", entity_text)

    # Fuzzy fallback if no exact matches
    if not matches and fuzzy_threshold < 100:
        normalized_entity = normalize_text(entity_text)
        window_size = len(entity_text)
        for i in range(len(text) - window_size + 1):
            candidate = text[i : i + window_size]
            # Skip candidates that span newlines (entity names don't cross lines)
            if "\n" in candidate:
                continue
            ratio = fuzz.ratio(normalized_entity, normalize_text(candidate))
            if ratio >= fuzzy_threshold:
                matches.append((i, i + window_size, candidate))

    return matches


def resolve_overlaps(
    replacements: list[tuple[int, int, str, str]],
) -> list[tuple[int, int, str, str]]:
    """Resolve overlapping replacements by keeping the longest match.

    Each replacement is (start, end, original_text, cipher).
    Returns de-duplicated, non-overlapping list sorted by start position.
    """
    if not replacements:
        return []

    # Sort by start position, then longest first for ties
    sorted_reps = sorted(replacements, key=lambda x: (x[0], -(x[1] - x[0])))

    result: list[tuple[int, int, str, str]] = []
    last_end = -1

    for start, end, original, cipher in sorted_reps:
        if start >= last_end:
            result.append((start, end, original, cipher))
            last_end = end
        else:
            # Overlapping — skip the shorter one (already kept the first/longest)
            logger.debug(
                "Skipping overlapping replacement '%s' at %d:%d (conflicts with prior ending at %d)",
                original,
                start,
                end,
                last_end,
            )

    return result


def apply_replacements(
    text: str,
    replacements: list[tuple[int, int, str, str]],
) -> str:
    """Apply replacements to text using end-to-start parts-based approach.

    Each replacement is (start, end, original_text, cipher).
    Replacements must be non-overlapping (call resolve_overlaps first).
    """
    if not replacements:
        return text

    sorted_reps = sorted(replacements, key=lambda x: x[0], reverse=True)

    parts: list[str] = []
    tail_index = len(text)

    for start, end, original, cipher in sorted_reps:
        if start < 0 or end > len(text):
            logger.warning(
                "Replacement bounds %d:%d for '%s' outside text length %d",
                start, end, original, len(text),
            )
            continue

        slice_text = text[start:end]
        if slice_text != original:
            logger.warning(
                "Text mismatch at %d:%d, expected '%s' but found '%s'",
                start, end, original, slice_text,
            )
            continue

        if end > tail_index:
            logger.warning(
                "Replacement '%s' at %d:%d overlaps a later substitution; skipping",
                original, start, end,
            )
            continue

        parts.append(text[end:tail_index])
        parts.append(cipher)
        tail_index = start

    parts.append(text[:tail_index])
    parts.reverse()

    return "".join(parts)
