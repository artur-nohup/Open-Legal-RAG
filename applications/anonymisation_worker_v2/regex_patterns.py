"""German & EU-specific regex patterns for PII detection.

Pass 1 pre-cleaning: removes structured PII (emails, registry numbers, etc.)
before the text goes to the LLM for entity extraction.
"""

import re
from dataclasses import dataclass


@dataclass
class RegexPiiMatch:
    """A PII match found by regex."""
    start: int
    end: int
    category: str
    text: str


# --- Pattern definitions ---

PATTERNS: list[tuple[str, re.Pattern, str]] = [
    # Handelsregisternummer (HRA/HRB 12345, HR A 12345)
    ("HANDELSREGISTER", re.compile(r"\bHR\s?[AB]\s?\d{1,6}\b", re.IGNORECASE), "ORGANIZATION_ID"),

    # German Steuernummer (tax number) — slash format: 12/345/67890
    ("STEUERNUMMER", re.compile(r"\b\d{2,4}/\d{3}/\d{4,5}\b"), "TAX_ID"),

    # German Steuer-ID (11-digit, may have spaces): 12 345 678 901
    ("STEUER_ID", re.compile(r"\b\d{2}\s?\d{3}\s?\d{3}\s?\d{3}\b"), "TAX_ID"),

    # EU VAT IDs (all member states)
    ("EU_VAT", re.compile(
        r"\b(?:"
        r"ATU\d{8}|"                    # Austria
        r"BE[01]\d{9}|"                 # Belgium
        r"BG\d{9,10}|"                  # Bulgaria
        r"CY\d{8}[A-Z]|"               # Cyprus
        r"CZ\d{8,10}|"                 # Czech Republic
        r"DE\d{9}|"                     # Germany
        r"DK\d{8}|"                     # Denmark
        r"EE\d{9}|"                     # Estonia
        r"EL\d{9}|"                     # Greece
        r"ES[A-Z0-9]\d{7}[A-Z0-9]|"    # Spain
        r"FI\d{8}|"                     # Finland
        r"FR[A-Z0-9]{2}\d{9}|"         # France
        r"HR\d{11}|"                    # Croatia
        r"HU\d{8}|"                     # Hungary
        r"IE\d{7}[A-Z]{1,2}|"          # Ireland
        r"IT\d{11}|"                    # Italy
        r"LT\d{9,12}|"                 # Lithuania
        r"LU\d{8}|"                     # Luxembourg
        r"LV\d{11}|"                    # Latvia
        r"MT\d{8}|"                     # Malta
        r"NL\d{9}B\d{2}|"              # Netherlands
        r"PL\d{10}|"                    # Poland
        r"PT\d{9}|"                     # Portugal
        r"RO\d{2,10}|"                  # Romania
        r"SE\d{12}|"                    # Sweden
        r"SI\d{8}|"                     # Slovenia
        r"SK\d{10}"                     # Slovakia
        r")\b"
    ), "TAX_ID"),

    # IBAN (backup — Azure usually catches this)
    ("IBAN", re.compile(r"\b[A-Z]{2}\d{2}\s?(?:\d{4}\s?){2,7}\d{1,4}\b"), "IBAN"),

    # BIC/SWIFT (backup)
    ("BIC", re.compile(r"\b[A-Z]{4}[A-Z]{2}[A-Z0-9]{2}(?:[A-Z0-9]{3})?\b"), "SWIFT"),

    # German phone numbers: +49 30 12345678, 030/12345678, 0170-1234567
    ("DE_PHONE", re.compile(
        r"(?:\+49\s?|0049\s?|0)"        # country code or leading 0
        r"[\d\s/\-]{6,15}"              # digits with separators
        r"\d"                            # must end with digit
    ), "PHONE_NUMBER"),

    # Email addresses
    ("EMAIL", re.compile(
        r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"
    ), "EMAIL"),

    # PLZ + City (German postal code): 10115 Berlin, 60325 Frankfurt am Main
    ("PLZ_CITY", re.compile(
        r"\b\d{5}[^\S\n]+[A-ZÜÖÜ][a-züöüß]+(?:[^\S\n]+(?:am|an|der|bei|im|ob|in|a\.d\.|a\.)[^\S\n]+[A-ZÜÖÜ][a-züöüß]+|[^\S\n]+[A-ZÜÖÜ][a-züöüß]+)*\b"
    ), "ADDRESS"),

    # German dates: 01.01.2025, 1.1.2025
    ("DE_DATE", re.compile(r"\b\d{1,2}\.\d{1,2}\.\d{2,4}\b"), "DATE"),

    # German Personalausweisnummer (ID card): L01X00T47 (1 letter + 8 alphanum)
    ("PERSONALAUSWEIS", re.compile(r"\b[A-Z][A-Z0-9]{8}\b"), "ID_DOCUMENT"),

    # Sozialversicherungsnummer: 12 170366 M 001 (2dig space 6dig space letter space 3dig)
    ("SOZIALVERSICHERUNG", re.compile(
        r"\b\d{2}\s\d{6}\s[A-Z]\s\d{3}\b"
    ), "SOCIAL_SECURITY"),
]


def find_regex_pii(text: str) -> list[RegexPiiMatch]:
    """Find all regex-based PII matches in the given text."""
    matches: list[RegexPiiMatch] = []
    for _name, pattern, category in PATTERNS:
        for m in pattern.finditer(text):
            matches.append(RegexPiiMatch(
                start=m.start(),
                end=m.end(),
                category=category,
                text=m.group(),
            ))
    return matches


def apply_regex_redactions(text: str, matches: list[RegexPiiMatch]) -> tuple[str, int]:
    """Replace regex PII matches with [CATEGORY] placeholders.

    Returns (redacted_text, count_of_replacements).
    Processes from end to start to preserve offsets.
    """
    if not matches:
        return text, 0

    sorted_matches = sorted(matches, key=lambda m: m.start, reverse=True)

    # Deduplicate overlapping matches (keep longest)
    final: list[RegexPiiMatch] = []
    used_positions: set[int] = set()
    for m in sorted_matches:
        pos_range = set(range(m.start, m.end))
        if not pos_range.intersection(used_positions):
            final.append(m)
            used_positions.update(pos_range)

    result = list(text)
    for m in final:
        placeholder = f"[{m.category}]"
        result[m.start:m.end] = list(placeholder)

    return "".join(result), len(final)
