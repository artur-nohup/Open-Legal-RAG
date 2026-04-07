#!/usr/bin/env python3
"""
Run 5 random text files from data/samples through the agentic chunker's LLM pipeline.

Uses generate_batch() with batch_size=5 to process all concurrently.
"""

from __future__ import annotations

import asyncio
import os
import random
import sys
import time
from pathlib import Path

# Add the parent directory to sys.path so we can import agentic_chunker as a package
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

# Load environment variables from .env file before importing modules
from dotenv import load_dotenv

# Load .env from the agentic_chunker directory
env_path = Path(__file__).parent.parent / ".env"
load_dotenv(env_path)

# Now import the chunker modules (after env is loaded)
from agentic_chunker import (
    ChunkingClient,
    GenerationResult,
    ChunkingExecutor,
    Chunk,
    RegexRegistry,
    settings,
)
from agentic_chunker.storage.persistence import generate_doc_id, save_document
from agentic_chunker.storage.settings import Settings


def get_random_txt_files(txt_dir: Path, n: int = 5) -> list[Path]:
    """Get n random .txt files from the directory, excluding _manifest.json.txt."""
    all_txt_files = [
        f for f in txt_dir.glob("*.txt")
        if f.name != "_manifest.json.txt"
    ]

    if len(all_txt_files) < n:
        print(f"Warning: Only found {len(all_txt_files)} txt files, using all of them")
        return all_txt_files

    return random.sample(all_txt_files, n)


def describe_template_structure(template) -> str:
    """Generate a brief description of the template structure."""
    if template is None:
        return "N/A"

    rule_counts = {"line_range": 0, "regex_split": 0, "predefined_split": 0}

    def count_rules(rules, depth=0):
        for rule in rules:
            method = getattr(rule, "method", "unknown")
            if method in rule_counts:
                rule_counts[method] += 1

            # Check for children
            if hasattr(rule, "children") and rule.children is not None:
                count_rules([rule.children.rule], depth + 1)

    count_rules(template.chunks)

    parts = []
    if rule_counts["line_range"] > 0:
        parts.append(f"{rule_counts['line_range']} line_range")
    if rule_counts["regex_split"] > 0:
        parts.append(f"{rule_counts['regex_split']} regex_split")
    if rule_counts["predefined_split"] > 0:
        parts.append(f"{rule_counts['predefined_split']} predefined_split")

    total = sum(rule_counts.values())
    return f"{total} rules: {', '.join(parts)}" if parts else "0 rules"


def extract_regex_patterns(template) -> list[str]:
    """Extract all regex patterns from the template for the registry."""
    patterns = []

    def extract_from_rules(rules):
        for rule in rules:
            method = getattr(rule, "method", "")
            if method == "regex_split":
                patterns.append(rule.pattern)

            # Check for children
            if hasattr(rule, "children") and rule.children is not None:
                extract_from_rules([rule.children.rule])

    if template is not None:
        extract_from_rules(template.chunks)

    return patterns


async def main():
    print("=" * 80)
    print("AGENTIC CHUNKER - BATCH PROCESSING TEST (data/samples)")
    print("=" * 80)
    print()

    # Paths - use data/samples directory
    base_dir = Path(__file__).parent.parent
    txt_dir = base_dir / "data" / "samples"
    data_dir = Path(__file__).parent / "data" / "chunker_output"
    registry_path = Path(__file__).parent / "data" / "regex_registry.json"

    # Check if directory exists
    if not txt_dir.exists():
        print(f"ERROR: Sample directory does not exist: {txt_dir}")
        return

    # Ensure output directories exist
    data_dir.mkdir(parents=True, exist_ok=True)
    registry_path.parent.mkdir(parents=True, exist_ok=True)

    # Initialize settings and verify
    s = Settings()
    print(f"Model: {s.MODEL_NAME}")
    print(f"Batch Size: {s.BATCH_SIZE}")
    print(f"Data Dir: {data_dir}")
    print(f"Sample Dir: {txt_dir}")
    print()

    # Get 5 random txt files
    print("Selecting 5 random text files...")
    txt_files = get_random_txt_files(txt_dir, n=5)

    for i, f in enumerate(txt_files, 1):
        print(f"  {i}. {f.name}")
    print()

    # Read file contents
    print("Reading file contents...")
    texts = []
    filenames = []
    for f in txt_files:
        try:
            content = f.read_text(encoding="utf-8")
            texts.append(content)
            filenames.append(f.name)
            print(f"  - {f.name}: {len(content):,} chars, {len(content.splitlines())} lines")
        except Exception as e:
            print(f"  - ERROR reading {f.name}: {e}")

    if not texts:
        print("No files to process!")
        return

    print()

    # Initialize client and registry
    print("Initializing ChunkingClient...")
    client = ChunkingClient(s)

    print("Initializing RegexRegistry...")
    registry = RegexRegistry(persistence_path=registry_path)

    print()
    print("-" * 80)
    print("PROCESSING BATCH (all 5 concurrent)...")
    print("-" * 80)
    print()

    # Process batch and measure total wall clock time
    batch_start = time.perf_counter()

    try:
        results: list[GenerationResult] = await client.generate_batch(texts)
    except Exception as e:
        print(f"BATCH ERROR: {e}")
        await client.close()
        return

    batch_latency_ms = (time.perf_counter() - batch_start) * 1000

    print(f"Batch completed in {batch_latency_ms:.0f}ms (wall clock)")
    print()

    # Process each result
    print("-" * 80)
    print("RESULTS SUMMARY")
    print("-" * 80)
    print()

    total_chunks = 0
    total_tokens = 0
    successful = 0

    for i, (filename, text, result) in enumerate(zip(filenames, texts, results), 1):
        print(f"[{i}] {filename}")
        print("-" * 40)

        if result.error:
            print(f"    ERROR: {result.error}")
            print(f"    Latency: {result.latency_ms:.0f}ms")
            print()
            continue

        successful += 1
        template = result.template

        # Execute chunking
        try:
            executor = ChunkingExecutor(template, regex_registry=registry)
            chunks = executor.execute(text)
        except Exception as e:
            print(f"    EXECUTOR ERROR: {e}")
            print(f"    Tokens: {result.tokens_used:,}")
            print(f"    Latency: {result.latency_ms:.0f}ms")
            print()
            continue

        # Save document
        try:
            doc_id = generate_doc_id()
            save_path = save_document(data_dir, doc_id, text, template, chunks)
            print(f"    Saved: {doc_id}")
        except Exception as e:
            print(f"    SAVE ERROR: {e}")

        # Record regex patterns
        try:
            patterns = extract_regex_patterns(template)
            if patterns:
                registry.record_patterns(patterns)
                print(f"    Regex patterns recorded: {len(patterns)}")
        except Exception as e:
            print(f"    REGISTRY ERROR: {e}")

        # Summary stats
        num_chunks = len(chunks)
        total_chunks += num_chunks
        total_tokens += result.tokens_used

        template_desc = describe_template_structure(template)

        print(f"    Chunks: {num_chunks}")
        print(f"    Tokens: {result.tokens_used:,}")
        print(f"    Latency: {result.latency_ms:.0f}ms")
        print(f"    Template: {template_desc}")
        print()

    # Final summary
    print("=" * 80)
    print("BATCH SUMMARY")
    print("=" * 80)
    print(f"  Files processed: {len(texts)}")
    print(f"  Successful: {successful}")
    print(f"  Failed: {len(texts) - successful}")
    print(f"  Total chunks: {total_chunks}")
    print(f"  Total tokens: {total_tokens:,}")
    print(f"  Total batch latency (wall clock): {batch_latency_ms:.0f}ms")
    if successful > 0:
        print(f"  Avg latency per doc: {batch_latency_ms / len(texts):.0f}ms")
        print(f"  Avg tokens per doc: {total_tokens / successful:,.0f}")
    print()

    # Show learned presets if any
    presets = registry.get_learned_presets()
    if presets:
        print("Learned regex presets:")
        for p in presets:
            print(f"  [{p['number']}] {p['pattern'][:60]}... (used {p['usage_count']}x)")

    await client.close()
    print("\nDone!")


if __name__ == "__main__":
    asyncio.run(main())
