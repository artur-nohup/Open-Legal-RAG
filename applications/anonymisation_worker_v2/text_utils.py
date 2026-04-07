"""Text utilities: Unicode normalization, sub-chunking, skip-term filtering.

Recycled from the original anonymizer repository production branch processor.py.
"""

import re
import unicodedata
from typing import Optional


# ---------------------------------------------------------------------------
# Skip-term filtering — terms that should NEVER be anonymised
# ---------------------------------------------------------------------------

_NEVER_REDACT_TERMS_SOURCE: list[str] = [
    # English contract defined terms
    "buyer", "buyers", "buyer's", "buyer(s)",
    "purchaser", "purchasers", "purchaser's", "purchaser(s)",
    "confidential", "agreement", "the agreement", "agreements",
    "disclosure", "disclosures",
    "seller", "sellers", "seller's", "seller(s)",
    "target", "target company", "company", "the company", "companies",
    "shareholder", "shareholders", "shareholder(s)",
    "share", "shares",
    "interested party", "interested parties",
    "party", "parties", "the parties",
    "affiliate", "affiliates",
    "disclosing party", "disclosing parties",
    # Domain-specific terms that must remain visible
    "sellers' guarantees", "data room", "data-storage stick", "data stick",
    "books", "tax authority", "w&i insurance", "handelsgesetzbuch",
    "target subsidiaries", "united nations", "betriebsrat",
    "european union council", "european union",
    "company group", "group company", "group companies",
    # SPA defined terms
    "material agreements", "material agreement",
    "financial statements", "management accounts",
    "transaction", "transactions",
    "know-how", "intellectual property rights", "intellectual property",
    "governmental permits", "governmental authority", "governmental authorities",
    "leased real estate", "owned real estate", "real estate",
    "key employees", "key employee",
    "closing", "closing date", "signing date", "scheduled closing date",
    "closing conditions", "closing actions", "closing memorandum",
    "closing bring down certificate", "closing bring down of disclosures",
    "leakage", "permitted leakage", "leakage warranty",
    "general cap", "overall cap", "de minimis amount", "deductible",
    "information technology", "collective agreements",
    "sellers' fundamental warranties", "sellers' operational warranties",
    "sellers' knowledge", "sellers' related parties", "sellers' related party",
    "sellers' representatives", "sellers' representative",
    "individual seller allocation",
    "beneficiary", "beneficiaries",
    "taxes", "tax indemnity", "tax liability",
    "encumbrances", "encumbrance",
    "public subsidies", "public subsidy",
    "purchaser contact person",
    "relevant authorities",
    "fairly disclosed", "disclosure letter",
    "dribo amount 1", "dribo amount 2",
    "dribo seller 1", "dribo seller 2", "dribo sellers",
    "dribo shares", "dribo spa",
    "effective date",
    # NDA defined terms
    "confidentiality agreement", "non-disclosure agreement", "nda",
    "confidential information",
    "receiving party", "receiving parties",
    "disclosing party", "disclosing parties",
    "interested party", "interested parties",
    "evaluation material", "evaluation materials",
    "data room", "virtual data room",
    "authorized recipients", "authorized recipient",
    "internal representatives", "external representatives",
    "representatives",
    "proposed transaction", "the transaction",
    "information memorandum",
    "procedure letter", "procedure letter i",
    "disclosing parties",
    "sellers information document", "seller's information document",
    # Generic party labels often capitalised in contracts
    "the client", "the clients", "client",
    "the board of directors", "board of directors",
    "the management", "management",
    "the advisor", "the advisors", "advisor", "advisors",
    "the agent", "the agents",
    "the lender", "the lenders", "lender", "lenders",
    "the borrower", "the borrowers", "borrower", "borrowers",
    "the guarantor", "the guarantors", "guarantor", "guarantors",
    "the issuer", "the issuers", "issuer", "issuers",
    "the trustee", "the trustees", "trustee", "trustees",
    # Legal system references (not locations)
    "german law", "english law", "swiss law", "new york law",
    "french law", "dutch law", "luxembourg law",
    "applicable law", "governing law",
    # Generic legal/corporate terms
    "gmbh", "gmbhg", "ag", "s.a.r.l.", "sarl", "s.à r.l.",
    "holdco", "the group", "group",
    "corporate finance",
    "m&a advisor", "financial adviser", "financial advisor",
    "wirtschaftsprüfungsgesellschaft",
    # German counterparts
    "käufer", "käuferin", "käuferinnen", "käufer(s)",
    "kaeufer", "kaeuferin", "kaeuferinnen",
    "vertraulich", "vereinbarung", "die vereinbarung", "vereinbarungen",
    "offenlegung", "offenlegungen",
    "verkäufer", "verkäuferin", "verkäuferinnen",
    "verkaeufer", "verkaeuferin", "verkaeuferinnen",
    "zielgesellschaft", "zielunternehmen",
    "unternehmen", "das unternehmen",
    "gesellschaft", "gesellschafter", "gesellschafterin", "gesellschafterinnen",
    "aktionär", "aktionärin", "aktionäre", "aktionärinnen",
    "aktionaer", "aktionaerin", "aktionaere", "aktionaerinnen",
    "interessent", "interessenten", "interessentin",
    "interessierte partei", "parteien", "die parteien",
    "verbundene unternehmen", "verbundenes unternehmen",
    "verbundene parteien", "offenlegende partei", "offenlegende parteien",
]

_SECTION_KEYWORDS: tuple[str, ...] = (
    "section", "sec.", "clause", "cl.", "article", "art.",
    "paragraph", "para.", "schedule", "annex", "exhibit",
    "abschnitt", "abs.", "klausel", "artikel", "paragraf",
    "§", "§§", "anlage", "ziffer",
)

_SECTION_REFERENCE_PATTERN = re.compile(r"\d+[a-z0-9.\-]*(?:\([a-z0-9]+\))*$", re.IGNORECASE)
_ENUMERATION_PATTERN = re.compile(r"^\(?\d+[a-z0-9.\-]*\)$", re.IGNORECASE)


def _normalize_skip_term(value: str) -> str:
    cleaned = value.strip().lower().replace("\u2019", "'")
    return re.sub(r"\s+", " ", cleaned)


def _strip_edge_punctuation(value: str) -> str:
    return value.strip(".,;:!?\"'[]{}")


def _remove_parentheses(value: str) -> str:
    return value.replace("(", "").replace(")", "")


def _ascii_fold(value: str) -> str:
    return unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")


def _build_skip_term_set(values: list[str]) -> set[str]:
    terms: set[str] = set()
    for raw in values:
        normalized = _strip_edge_punctuation(_normalize_skip_term(raw))
        if not normalized:
            continue
        variants = {normalized, _remove_parentheses(normalized)}
        folded = _ascii_fold(normalized)
        if folded:
            variants.add(folded)
            variants.add(_remove_parentheses(folded))
        terms.update(v for v in variants if v)
    return terms


_NEVER_REDACT_TERMS: set[str] = _build_skip_term_set(_NEVER_REDACT_TERMS_SOURCE)


def should_skip_entity_text(text: str) -> bool:
    """Return True if the detected entity text should be ignored (legal term, section ref, etc.)."""
    if not text:
        return False

    normalized = text.strip().lower().replace("\u2019", "'")
    if not normalized:
        return False

    collapsed = re.sub(r"\s+", " ", normalized)
    trimmed = _strip_edge_punctuation(collapsed)
    if not trimmed:
        return False

    # Check against never-redact terms
    variants = {normalized, collapsed, trimmed, _remove_parentheses(trimmed)}
    for candidate in list(variants):
        folded = _ascii_fold(candidate)
        if folded:
            variants.add(folded)
            variants.add(_remove_parentheses(folded))

    for candidate in variants:
        if candidate in _NEVER_REDACT_TERMS:
            return True

    compact = trimmed.replace(" ", "")

    # Skip enumerations: "1)", "(2)", "3.1(a)"
    if _ENUMERATION_PATTERN.fullmatch(compact):
        return True

    # Skip section/clause references
    normalized_section = re.sub(r"\s+", " ", trimmed)
    for keyword in _SECTION_KEYWORDS:
        if keyword in {"§", "§§"}:
            if normalized_section.startswith(keyword):
                remainder = normalized_section[len(keyword):].strip()
            else:
                continue
        else:
            if not normalized_section.startswith(f"{keyword} "):
                continue
            remainder = normalized_section[len(keyword) + 1:]

        remainder_compact = remainder.replace(" ", "").rstrip(".)")
        if remainder_compact and _SECTION_REFERENCE_PATTERN.fullmatch(remainder_compact):
            return True

    # Isolated section symbols: "§ 139"
    if normalized_section.startswith("§"):
        remainder = normalized_section.lstrip("§").strip()
        remainder_compact = remainder.replace(" ", "").rstrip(".)")
        if remainder_compact and _SECTION_REFERENCE_PATTERN.fullmatch(remainder_compact):
            return True

    # Skip "Party A", "Party B"
    if re.fullmatch(r"party\s+[a-z]", normalized_section):
        return True

    return False


# ---------------------------------------------------------------------------
# Unicode normalization
# ---------------------------------------------------------------------------

def normalize_text(text: str) -> str:
    """Normalize text for fuzzy matching and comparisons."""
    if text is None:
        return ""
    t = unicodedata.normalize("NFKC", text)
    # Remove zero-width characters
    t = t.replace("\u200b", "").replace("\u200c", "").replace("\u200d", "")
    # Normalize spaces
    t = t.replace("\u00A0", " ")
    # Normalize quotes and dashes
    t = (t
         .replace("\u2019", "'").replace("\u2018", "'").replace("\u02BC", "'")
         .replace("\u201C", '"').replace("\u201D", '"')
         .replace("\u2013", "-").replace("\u2014", "-"))
    # Collapse whitespace
    t = re.sub(r"\s+", " ", t)
    return t.lower().strip()


# ---------------------------------------------------------------------------
# Context window building
# ---------------------------------------------------------------------------

def build_context_window(
    chunks: list[dict],
    index: int,
    overlap_chars: int = 500,
) -> tuple[str, str, str]:
    """Build a context window around the given chunk index.

    Returns (prefix_context, main_content, suffix_context).
    """
    main_content = chunks[index].get("content", "")

    prefix_context = ""
    if index > 0:
        prev_content = chunks[index - 1].get("content", "")
        if len(prev_content) > overlap_chars:
            prefix_context = prev_content[-overlap_chars:]
        else:
            prefix_context = prev_content

    suffix_context = ""
    if index < len(chunks) - 1:
        next_content = chunks[index + 1].get("content", "")
        if len(next_content) > overlap_chars:
            suffix_context = next_content[:overlap_chars]
        else:
            suffix_context = next_content

    return prefix_context, main_content, suffix_context


def format_context_for_llm(
    prefix_context: str,
    main_content: str,
    suffix_context: str,
) -> str:
    """Format text with context markers for the LLM prompt."""
    parts = []
    if prefix_context:
        parts.append(f"[CONTEXT_BEFORE]{prefix_context}[/CONTEXT_BEFORE]\n\n")
    parts.append(main_content)
    if suffix_context:
        parts.append(f"\n\n[CONTEXT_AFTER]{suffix_context}[/CONTEXT_AFTER]")
    return "".join(parts)


# ---------------------------------------------------------------------------
# Sub-chunking (safety net for oversized chunks)
# ---------------------------------------------------------------------------

def sub_chunk_text(text: str, max_chars: int = 16000, overlap: int = 200) -> list[str]:
    """Split text into sub-chunks if it exceeds max_chars.

    Uses priority-based splitting: paragraph -> line -> whitespace -> hard cut.
    Returns a list of sub-chunks (or [text] if no splitting needed).
    """
    if len(text) <= max_chars:
        return [text]

    chunks: list[str] = []
    start = 0

    while start < len(text):
        end = min(start + max_chars, len(text))

        if end >= len(text):
            chunks.append(text[start:])
            break

        # Try paragraph break
        split_idx = text.rfind("\n\n", start, end)
        if split_idx != -1 and split_idx > start + max_chars // 2:
            split_idx += 2  # after the double newline
        else:
            # Try line break
            split_idx = text.rfind("\n", start, end)
            if split_idx != -1 and split_idx > start + max_chars // 2:
                split_idx += 1
            else:
                # Try whitespace
                split_idx = text.rfind(" ", start + max_chars // 2, end)
                if split_idx != -1:
                    split_idx += 1
                else:
                    # Hard cut
                    split_idx = end

        chunks.append(text[start:split_idx])
        start = max(split_idx - overlap, split_idx)

        # Ensure progress
        if start >= split_idx:
            start = split_idx

    return chunks
