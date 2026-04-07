from __future__ import annotations

"""Entity extraction via LLM: prompt loading, calling, response parsing, validation.

Ported from the original anonymizer repository production branch processor.py.
"""

import json
import logging
import re
from pathlib import Path

from .llm_client import LLMRuntime, call_llm
from .text_utils import normalize_text, should_skip_entity_text

logger = logging.getLogger(__name__)

# Valid entity types the LLM may return
VALID_ENTITY_TYPES = frozenset({
    "PERSON", "COMPANY", "COURT", "ADDRESS", "LOCATION",
    "DATE", "NUMBER", "AMOUNT", "PRODUCT", "EMAIL", "PHONE", "URL",
})

# Load prompts from disk once at import time
_PROMPTS_DIR = Path(__file__).parent / "prompts"
SYSTEM_PROMPT = (_PROMPTS_DIR / "system_prompt.txt").read_text(encoding="utf-8")
EXTRACTION_PROMPT_TEMPLATE = (_PROMPTS_DIR / "extraction_prompt.txt").read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Cipher mapping helpers
# ---------------------------------------------------------------------------

def _index_to_letters(index: int) -> str:
    """Convert an index to alphabetical sequence (A, B, ..., Z, AA, AB, ...)."""
    index = max(0, index)
    letters = []
    while True:
        index, remainder = divmod(index, 26)
        letters.append(chr(ord("A") + remainder))
        if index == 0:
            break
        index -= 1
    return "".join(reversed(letters))


def generate_cipher(entity_type: str, counters: dict[str, int]) -> str:
    """Generate a deterministic cipher value for a given entity type.

    COURT always returns the fixed cipher 'COURT'.
    All others get TYPE_A, TYPE_B, etc.
    """
    normalized_type = entity_type.upper()
    if normalized_type == "COURT":
        return "COURT"
    current_index = counters.get(normalized_type, 0)
    counters[normalized_type] = current_index + 1
    return f"{normalized_type}_{_index_to_letters(current_index)}"


def sanitize_cipher(raw_cipher: str | None, entity_type: str) -> str:
    """Normalize a cipher string returned by the LLM."""
    if entity_type == "COURT":
        return "COURT"

    if not raw_cipher:
        return f"{entity_type}_A"

    cleaned = re.sub(r"[^A-Za-z0-9_]", "", str(raw_cipher)).upper()
    if not cleaned:
        return f"{entity_type}_A"

    if cleaned == entity_type:
        return f"{entity_type}_A"

    if cleaned.startswith(entity_type):
        suffix = cleaned[len(entity_type):].lstrip("_")
        suffix_clean = re.sub(r"[^A-Z0-9]", "", suffix) or "A"
        return f"{entity_type}_{suffix_clean}"

    if "_" in cleaned:
        suffix = cleaned.split("_", 1)[1]
        suffix_clean = re.sub(r"[^A-Z0-9]", "", suffix) or "A"
        return f"{entity_type}_{suffix_clean}"

    suffix_clean = re.sub(r"[^A-Z0-9]", "", cleaned)
    if not suffix_clean:
        suffix_clean = "A"
    return f"{entity_type}_{suffix_clean}"


# ---------------------------------------------------------------------------
# Prompt formatting
# ---------------------------------------------------------------------------

def format_existing_mappings(cipher_to_texts: dict[str, list[str]] | None) -> str:
    """Format existing cipher→texts mapping for the LLM prompt."""
    if cipher_to_texts:
        lines = ["EXISTING MAPPINGS:"]
        for cipher in sorted(cipher_to_texts.keys()):
            texts = ", ".join(f'"{t}"' for t in sorted(cipher_to_texts[cipher]))
            lines.append(f"{cipher}: {texts}")
        return "\n".join(lines)
    return "EXISTING MAPPINGS:\n(none yet)"


def build_extraction_prompt(
    chunk_text: str,
    cipher_to_texts: dict[str, list[str]] | None,
) -> str:
    """Build the user-content prompt for entity extraction."""
    mappings_str = format_existing_mappings(cipher_to_texts)
    return (
        EXTRACTION_PROMPT_TEMPLATE
        .replace("{{EXISTING_MAPPINGS}}", mappings_str)
        .replace("{{CHUNK_TEXT}}", chunk_text)
    )


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------

def _create_replacement_pattern(entity_text: str, is_acronym: bool) -> str:
    """Create a Unicode-aware regex pattern for entity matching."""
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


def _chunk_contains_entity(chunk_text: str, entity_text: str) -> bool:
    """Check whether entity_text actually appears in chunk_text (with normalization)."""
    if not entity_text:
        return False

    is_acronym = len(entity_text) <= 3 and entity_text.isupper()
    base_pattern = _create_replacement_pattern(entity_text, is_acronym)

    try:
        if base_pattern and re.search(base_pattern, chunk_text, re.IGNORECASE):
            return True
    except re.error:
        pass

    # Normalized fallback
    normalized_chunk = normalize_text(chunk_text)
    normalized_entity = normalize_text(entity_text)
    if normalized_entity and normalized_entity in normalized_chunk:
        return True

    # Token-based fallback
    if normalized_entity:
        tokens = [tok for tok in normalized_entity.split(" ") if tok]
        if tokens:
            normalized_pattern = (
                r"\b" + r"[\s\W]+".join(re.escape(tok) for tok in tokens) + r"[\s\W]*"
            )
            try:
                if re.search(normalized_pattern, chunk_text, re.IGNORECASE):
                    return True
            except re.error:
                try:
                    if re.search(normalized_pattern, normalized_chunk):
                        return True
                except re.error:
                    pass

    return False


def _strip_context_markers(text: str) -> str:
    """Remove context markers to get only the main text for validation."""
    # Remove CONTEXT_BEFORE block
    text = re.sub(
        r"\[CONTEXT_BEFORE\].*?\[/CONTEXT_BEFORE\]\s*",
        "",
        text,
        flags=re.DOTALL,
    )
    # Remove CONTEXT_AFTER block
    text = re.sub(
        r"\s*\[CONTEXT_AFTER\].*?\[/CONTEXT_AFTER\]",
        "",
        text,
        flags=re.DOTALL,
    )
    return text


# ---------------------------------------------------------------------------
# Main extraction function
# ---------------------------------------------------------------------------

def extract_entities(
    runtime: LLMRuntime,
    chunk_text_with_context: str,
    cipher_to_texts: dict[str, list[str]] | None = None,
    limiter=None,
) -> tuple[list[dict], int, int]:
    """Extract new entity mappings from a chunk using the LLM.

    Args:
        runtime: Resolved anonymisation LLM runtime.
        chunk_text_with_context: The chunk text including context markers.
        cipher_to_texts: Existing cipher→texts mapping (document-wide).
        limiter: Optional AdaptiveRateLimiter for pacing API calls.

    Returns:
        (validated_mappings, prompt_tokens, completion_tokens)
        Each mapping is a dict with keys: text, type, cipher, is_acronym.
    """
    user_prompt = build_extraction_prompt(chunk_text_with_context, cipher_to_texts)

    result = call_llm(runtime, SYSTEM_PROMPT, user_prompt, limiter=limiter)

    prompt_tokens = result["prompt_tokens"]
    completion_tokens = result["completion_tokens"]

    # Parse the JSON response
    try:
        parsed = json.loads(result["content"])
    except json.JSONDecodeError:
        logger.warning("LLM returned invalid JSON, skipping chunk")
        return [], prompt_tokens, completion_tokens

    new_mappings = parsed.get("new_mappings", [])

    # Get the main text (without context) for validation
    main_text = _strip_context_markers(chunk_text_with_context)

    # Validate mappings
    validated: list[dict] = []
    for mapping in new_mappings:
        entity_type = mapping.get("type", "").upper()
        entity_text = str(mapping.get("text", ""))
        entity_text = entity_text.strip()

        # Validate entity type
        if entity_type not in VALID_ENTITY_TYPES:
            logger.warning(
                "Invalid entity type '%s' for '%s', skipping",
                mapping.get("type"),
                entity_text,
            )
            continue

        if not entity_text:
            logger.warning("Encountered empty entity text after trimming, skipping")
            continue

        # Check that the entity text actually appears in the main text
        if not _chunk_contains_entity(main_text, entity_text):
            logger.warning("Entity '%s' not found in main text, skipping", entity_text)
            continue

        # Skip legal terms and structural references
        if should_skip_entity_text(entity_text):
            logger.debug("Skipping legal/structural term: '%s'", entity_text)
            continue

        # Sanitize the cipher
        raw_cipher = mapping.get("cipher", "")
        sanitized = sanitize_cipher(raw_cipher, entity_type)

        validated.append({
            "text": entity_text,
            "type": entity_type,
            "cipher": sanitized,
            "is_acronym": bool(mapping.get("is_acronym", False)),
        })

    logger.info(
        "Extracted %d entities (%d valid) from chunk",
        len(new_mappings),
        len(validated),
    )

    return validated, prompt_tokens, completion_tokens
