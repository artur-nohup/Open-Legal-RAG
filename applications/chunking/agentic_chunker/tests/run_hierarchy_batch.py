"""Batch test: 10 hierarchical documents through the full LLM + validation pipeline.

Sends all 10 documents as a batch, validates each result, prints detailed
per-document reports, and saves results to disk.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from dotenv import load_dotenv

# Load env from the agentic_chunker package directory
load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from agentic_chunker.llm.client import ChunkingClient, GenerationResult
from agentic_chunker.llm.regex_registry import RegexRegistry
from agentic_chunker.core.executor import ChunkingExecutor
from agentic_chunker.storage.persistence import generate_doc_id, save_document
from agentic_chunker.storage.settings import Settings

SAMPLES_DIR = Path(__file__).resolve().parents[2] / "extracted_samples" / "txt"

SELECTED_FILES = [
    "10000735578_v1_NDA_160202_Einstein_NDA.txt",
    "10000438759_v1_Project_Eagle_-_Master_NDA_(20150629).txt",
    "10000839128_v5_10000839128_4_160315_NDA_Trocknungstechnik_Buchholz_Entwurf_R&P.txt",
    "10000900163_v2_10000900163_1_160413_NDA_Eckes_Entwurf_R&P.txt",
    "10000905549_v1_2016-04_Project_Benedetto_NDA_IK.txt",
    "10000822337_v1_160309_Alaska_NDA_mark-up_R&P.txt",
    "10000775180_v1_Shower_NDA.txt",
    "10000764569_v1_IMAP_Projekt_1064_e-power_NDA.txt",
    "10000868079_v2_10000868079_1_NDA_March2016_Maestro.txt",
    "10000728470_v1_NDA_Charly.txt",
]

SEP = "=" * 80
THIN = "-" * 80


def _count_depth(chunks: list) -> dict[int, int]:
    """Count chunks per depth level."""
    depths: dict[int, int] = {}
    for c in chunks:
        depths[c.depth] = depths.get(c.depth, 0) + 1
    return dict(sorted(depths.items()))


def _print_result(
    idx: int,
    filename: str,
    text: str,
    result: GenerationResult,
    registry: RegexRegistry,
) -> bool:
    """Print detailed report for one document. Returns True if it passed validation."""
    lines = text.split("\n")
    print(f"\n{SEP}")
    print(f"[{idx + 1}/10] {filename}")
    print(f"  Lines: {len(lines)}")
    print(f"  Attempts: {result.attempts}  |  Tokens: {result.tokens_used}  |  Latency: {result.latency_ms:.0f}ms")

    if result.error:
        print(f"  ERROR: {result.error}")
        return False

    if result.template is None:
        print("  ERROR: No template returned (parsed=None)")
        return False

    # Execute to get chunks
    try:
        executor = ChunkingExecutor(result.template, regex_registry=registry)
        chunks = executor.execute(text)
    except Exception as exc:
        print(f"  EXECUTION ERROR: {exc}")
        return False

    # Chunk stats
    depth_counts = _count_depth(chunks)
    top_level = [c for c in chunks if c.depth == 0]
    max_depth = max(depth_counts.keys()) if depth_counts else 0

    print(f"  Top-level chunks: {len(top_level)}  |  Total chunks: {len(chunks)}  |  Max depth: {max_depth}")
    print(f"  Chunks per depth: {depth_counts}")

    # Show template structure
    print(f"\n  Template ({len(result.template.chunks)} top-level rules):")
    for i, rule in enumerate(result.template.chunks):
        rtype = rule.method
        detail = ""
        if hasattr(rule, "pattern"):
            detail = f" pattern='{rule.pattern}'"
        elif hasattr(rule, "pattern_name"):
            detail = f" pattern_name={rule.pattern_name.value}"
        elif hasattr(rule, "start"):
            detail = f" start={rule.start} end={rule.end}"
        has_children = " → has children" if rule.children else ""
        print(f"    [{i}] {rtype}{detail}{has_children}")

        # Show children recursively
        child = rule.children
        indent = 2
        while child:
            cr = child.rule
            ctype = cr.method
            cdetail = ""
            if hasattr(cr, "pattern"):
                cdetail = f" pattern='{cr.pattern}'"
            elif hasattr(cr, "pattern_name"):
                cdetail = f" pattern_name={cr.pattern_name.value}"
            elif hasattr(cr, "start"):
                cdetail = f" start={cr.start} end={cr.end}"
            chas = " → has children" if cr.children else ""
            print(f"    {'  ' * indent}↳ {ctype}{cdetail}{chas}")
            child = cr.children
            indent += 1

    # Show sample chunks
    print(f"\n  Sample top-level chunks:")
    for c in top_level[:5]:
        preview = c.content[:80].replace("\n", " ↵ ")
        n_children = len(c.children)
        print(f"    L{c.start_line}-{c.end_line} ({c.end_line - c.start_line + 1} lines, {n_children} children): {preview}...")

    # Validation status
    if result.validation_errors:
        print(f"\n  VALIDATION WARNINGS ({len(result.validation_errors)}):")
        for e in result.validation_errors:
            print(f"    - {e.rule_name}: {e.message[:100]}")
        return False
    else:
        print(f"\n  VALIDATION: PASSED")
        return True


async def main() -> None:
    settings = Settings()
    print(f"Model: {settings.MODEL_NAME}")
    print(f"Max output tokens: {settings.MAX_OUTPUT_TOKENS}")
    print(f"Batch size (concurrency): {settings.BATCH_SIZE}")

    # Load documents
    texts: list[str] = []
    filenames: list[str] = []
    for name in SELECTED_FILES:
        path = SAMPLES_DIR / name
        if not path.exists():
            print(f"WARNING: {name} not found, skipping")
            continue
        texts.append(path.read_text(encoding="utf-8", errors="replace"))
        filenames.append(name)

    print(f"\nLoaded {len(texts)} documents")
    print(f"Total lines: {sum(len(t.split(chr(10))) for t in texts)}")

    # Initialize client and registry
    registry = RegexRegistry(
        persistence_path=Path("agentic_chunker/data/regex_registry_hierarchy_test.json"),
        promotion_threshold=3,
        top_n=10,
    )
    client = ChunkingClient(settings=settings)

    # Get learned presets (if any)
    learned = registry.get_learned_presets()
    if learned:
        print(f"Learned presets: {len(learned)}")

    # --- Batch generation ---
    print(f"\n{SEP}")
    print(f"Sending batch of {len(texts)} documents (max_retries=2)...")
    print(SEP)

    results = await client.generate_batch(texts, learned_presets=learned, max_retries=2)

    # --- Per-document reports ---
    passed = 0
    failed = 0
    total_tokens = 0
    total_attempts = 0
    data_dir = Path(settings.DATA_DIR)

    for idx, (filename, text, result) in enumerate(zip(filenames, texts, results)):
        ok = _print_result(idx, filename, text, result, registry)
        if ok:
            passed += 1
        else:
            failed += 1
        total_tokens += result.tokens_used
        total_attempts += result.attempts

        # Save result to disk
        if result.template is not None:
            try:
                executor = ChunkingExecutor(result.template, regex_registry=registry)
                chunks = executor.execute(text)
                doc_id = generate_doc_id()
                save_document(data_dir, doc_id, text, result.template, chunks)

                # Record regex patterns for the registry
                regex_patterns = []
                for chunk in chunks:
                    if chunk.rule_type == "regex_split":
                        regex_patterns.append(chunk.pattern_used)
                if regex_patterns:
                    registry.record_patterns(regex_patterns)
            except Exception:
                pass

    # --- Summary ---
    print(f"\n{SEP}")
    print("BATCH SUMMARY")
    print(SEP)
    print(f"  Documents: {len(results)}")
    print(f"  Passed validation: {passed}/{len(results)}")
    print(f"  Failed validation: {failed}/{len(results)}")
    print(f"  Total tokens: {total_tokens:,}")
    print(f"  Total attempts: {total_attempts} (avg {total_attempts / len(results):.1f} per doc)")
    print(f"  Avg tokens/doc: {total_tokens // len(results):,}")

    # Learned presets after this batch
    updated_presets = registry.get_learned_presets()
    if updated_presets:
        print(f"\n  Learned presets after batch:")
        for p in updated_presets:
            print(f"    [{p['number']}] {p['pattern']} (used {p['usage_count']}x)")

    await client.close()


if __name__ == "__main__":
    asyncio.run(main())
