"""Test the validation module against real NDA documents.

Exercises every rule with both intentionally bad and good templates
to verify detection and pass-through behaviour.
"""

from __future__ import annotations

import textwrap
from pathlib import Path

from agentic_chunker.core.models import (
    ChunkingTemplate,
    ChunkRule,
    LineRange,
    PredefinedSplit,
    RegexSplit,
)
from agentic_chunker.core.config import PredefinedPattern
from agentic_chunker.core.validation import (
    ValidationResult,
    Validator,
)

SAMPLES_DIR = Path(__file__).resolve().parents[2] / "extracted_samples" / "txt"
SATURN = SAMPLES_DIR / "10000442473_v1_Saturn_NDA.txt"
AMPHORA = SAMPLES_DIR / "10000438678_v1_Amphora_NDA_IK.txt"
COLOSSEUM = SAMPLES_DIR / "10000438709_v1_Project_Colosseum_NDA.txt"

SEP = "-" * 72


def _print_result(label: str, result: ValidationResult) -> None:
    status = "PASS" if result.passed else "FAIL"
    print(f"\n{SEP}")
    print(f"[{status}] {label}")
    if result.errors:
        for e in result.errors:
            print(f"  - {e.rule_name}: {e.message}")
    else:
        print("  (no errors)")


def load(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def main() -> None:
    v = Validator()
    saturn_text = load(SATURN)
    saturn_lines = len(saturn_text.split("\n"))
    print(f"Saturn NDA: {saturn_lines} lines")

    # ------------------------------------------------------------------
    # 1) GOOD template — numbered clause split covers whole doc
    # ------------------------------------------------------------------
    good = ChunkingTemplate(
        chunks=[
            LineRange(
                start=1,
                end=26,
            ),
            RegexSplit(
                pattern=r"^\d+\.\s",
                children=None,
            ),
        ]
    )
    _print_result("Good template (preamble + numbered clauses)", v.validate(good, saturn_text))

    # ------------------------------------------------------------------
    # 2) BAD: out-of-bounds line range
    # ------------------------------------------------------------------
    oob = ChunkingTemplate(
        chunks=[LineRange(start=1, end=999)]
    )
    _print_result("Out-of-bounds end=999", v.validate(oob, saturn_text))

    # ------------------------------------------------------------------
    # 3) BAD: start > end
    # ------------------------------------------------------------------
    inverted = ChunkingTemplate(
        chunks=[LineRange(start=50, end=10)]
    )
    _print_result("Inverted range start=50 end=10", v.validate(inverted, saturn_text))

    # ------------------------------------------------------------------
    # 4) BAD: invalid regex
    # ------------------------------------------------------------------
    bad_regex = ChunkingTemplate(
        chunks=[RegexSplit(pattern=r"(unclosed[")]
    )
    _print_result("Invalid regex", v.validate(bad_regex, saturn_text))

    # ------------------------------------------------------------------
    # 5) BAD: regex that matches nothing
    # ------------------------------------------------------------------
    no_match = ChunkingTemplate(
        chunks=[RegexSplit(pattern=r"^ARTICLE\s+\d+")]
    )
    _print_result("Regex matches nothing", v.validate(no_match, saturn_text))

    # ------------------------------------------------------------------
    # 6) BAD: overlapping top-level line ranges
    # ------------------------------------------------------------------
    overlap = ChunkingTemplate(
        chunks=[
            LineRange(start=1, end=30),
            LineRange(start=25, end=65),
        ]
    )
    _print_result("Overlapping ranges (1-30, 25-65)", v.validate(overlap, saturn_text))

    # ------------------------------------------------------------------
    # 7) BAD: out-of-order line ranges
    # ------------------------------------------------------------------
    ooo = ChunkingTemplate(
        chunks=[
            LineRange(start=30, end=65),
            LineRange(start=1, end=29),
        ]
    )
    _print_result("Out-of-order ranges", v.validate(ooo, saturn_text))

    # ------------------------------------------------------------------
    # 8) BAD: duplicate rules
    # ------------------------------------------------------------------
    dup = ChunkingTemplate(
        chunks=[
            RegexSplit(pattern=r"^\d+\.\s"),
            RegexSplit(pattern=r"^\d+\.\s"),
        ]
    )
    _print_result("Duplicate regex_split rules", v.validate(dup, saturn_text))

    # ------------------------------------------------------------------
    # 9) BAD: only covers 10 lines of 65-line doc → low coverage
    # ------------------------------------------------------------------
    tiny = ChunkingTemplate(
        chunks=[LineRange(start=1, end=10)]
    )
    _print_result("Low coverage (lines 1-10 only)", v.validate(tiny, saturn_text))

    # ------------------------------------------------------------------
    # 10) BAD: single chunk for entire doc → minimum chunk count
    # ------------------------------------------------------------------
    single = ChunkingTemplate(
        chunks=[LineRange(start=1, end=saturn_lines)]
    )
    _print_result("Single chunk for entire doc", v.validate(single, saturn_text))

    # ------------------------------------------------------------------
    # 11) GOOD: predefined pattern with nested children
    # ------------------------------------------------------------------
    nested = ChunkingTemplate(
        chunks=[
            LineRange(
                start=1,
                end=26,
            ),
            LineRange(
                start=27,
                end=saturn_lines,
                children=ChunkRule(
                    rule=PredefinedSplit(
                        pattern_name=PredefinedPattern.NUMBERED_CLAUSE_DOT,
                    )
                ),
            ),
        ]
    )
    _print_result("Nested: preamble + body with predefined split", v.validate(nested, saturn_text))

    # ------------------------------------------------------------------
    # 12) GOOD: full predefined split across entire doc
    # ------------------------------------------------------------------
    predef = ChunkingTemplate(
        chunks=[
            PredefinedSplit(
                pattern_name=PredefinedPattern.NUMBERED_CLAUSE_DOT,
            ),
        ]
    )
    _print_result("Predefined NUMBERED_CLAUSE_DOT on full doc", v.validate(predef, saturn_text))

    # ------------------------------------------------------------------
    # 13) Test format_for_retry output
    # ------------------------------------------------------------------
    result = v.validate(no_match, saturn_text)
    print(f"\n{SEP}")
    print("RETRY PROMPT (for 'regex matches nothing' case):")
    print(SEP)
    print(result.format_for_retry())

    # ------------------------------------------------------------------
    # 14) Run good template against second doc (Amphora)
    # ------------------------------------------------------------------
    if AMPHORA.exists():
        amphora_text = load(AMPHORA)
        amphora_lines = len(amphora_text.split("\n"))
        print(f"\n{SEP}")
        print(f"Amphora NDA: {amphora_lines} lines")

        amphora_good = ChunkingTemplate(
            chunks=[
                PredefinedSplit(
                    pattern_name=PredefinedPattern.NUMBERED_CLAUSE_DOT,
                ),
            ]
        )
        _print_result(
            "Amphora: NUMBERED_CLAUSE_DOT",
            v.validate(amphora_good, amphora_text),
        )

        # Also verify that a wrong pattern is correctly flagged
        amphora_bad = ChunkingTemplate(
            chunks=[
                PredefinedSplit(
                    pattern_name=PredefinedPattern.PARAGRAPH_SYMBOL,
                ),
            ]
        )
        _print_result(
            "Amphora: PARAGRAPH_SYMBOL (wrong pattern for this doc)",
            v.validate(amphora_bad, amphora_text),
        )

    # ------------------------------------------------------------------
    # 15) Run good template against third doc (Colosseum)
    #     Colosseum uses indented numbering — needs a custom regex.
    # ------------------------------------------------------------------
    if COLOSSEUM.exists():
        colosseum_text = load(COLOSSEUM)
        colosseum_lines = len(colosseum_text.split("\n"))
        print(f"\n{SEP}")
        print(f"Colosseum NDA: {colosseum_lines} lines")

        colosseum_good = ChunkingTemplate(
            chunks=[
                PredefinedSplit(
                    pattern_name=PredefinedPattern.ALL_CAPS_TITLE,
                ),
            ]
        )
        _print_result(
            "Colosseum: ALL_CAPS_TITLE",
            v.validate(colosseum_good, colosseum_text),
        )

    # ------------------------------------------------------------------
    # Summary
    # ------------------------------------------------------------------
    print(f"\n{'=' * 72}")
    print("All validation test scenarios executed.")


if __name__ == "__main__":
    main()
