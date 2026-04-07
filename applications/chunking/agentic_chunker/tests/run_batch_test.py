#!/usr/bin/env python3
"""
Test script to run 5 random text files through the agentic chunker's LLM pipeline.
Uses async batch API with batch_size=5 (all concurrent).
"""

from __future__ import annotations

import asyncio
import os
import random
import sys
import time
from pathlib import Path

# Set up paths before imports
script_dir = Path(__file__).parent
os.chdir(script_dir)

# Add parent to path so we can import agentic_chunker as a package
sys.path.insert(0, str(script_dir.parent))

# Now import the agentic_chunker modules
from agentic_chunker.llm_client import ChunkingClient, GenerationResult
from agentic_chunker.executor import ChunkingExecutor, Chunk
from agentic_chunker.persistence import generate_doc_id, save_document
from agentic_chunker.regex_registry import RegexRegistry
from agentic_chunker.settings import Settings
from agentic_chunker.models import ChunkingTemplate, RegexSplit, PredefinedSplit, LineRange


def get_random_txt_files(txt_dir: Path, count: int = 5) -> list[Path]:
    """Pick random .txt files from the directory, excluding manifest."""
    all_txt = [
        f for f in txt_dir.iterdir()
        if f.is_file() and f.suffix == ".txt" and f.name != "_manifest.json.txt"
    ]

    if len(all_txt) < count:
        print(f"Warning: Only found {len(all_txt)} txt files, using all of them")
        return all_txt

    return random.sample(all_txt, count)


def describe_template(template: ChunkingTemplate) -> str:
    """Create a brief description of the template structure."""
    rule_types = {"line_range": 0, "regex_split": 0, "predefined_split": 0}

    def count_rules(rules):
        for rule in rules:
            if isinstance(rule, LineRange):
                rule_types["line_range"] += 1
                if rule.children:
                    count_rules([rule.children.rule])
            elif isinstance(rule, RegexSplit):
                rule_types["regex_split"] += 1
                if rule.children:
                    count_rules([rule.children.rule])
            elif isinstance(rule, PredefinedSplit):
                rule_types["predefined_split"] += 1
                if rule.children:
                    count_rules([rule.children.rule])

    count_rules(template.chunks)

    parts = []
    for rt, count in rule_types.items():
        if count > 0:
            parts.append(f"{count} {rt}")

    total = sum(rule_types.values())
    return f"{total} rules ({', '.join(parts)})"


def extract_patterns(template: ChunkingTemplate) -> list[str]:
    """Extract all regex patterns from a template for the registry."""
    patterns = []

    def extract_from_rules(rules):
        for rule in rules:
            if isinstance(rule, RegexSplit):
                patterns.append(rule.pattern)
                if rule.children:
                    extract_from_rules([rule.children.rule])
            elif isinstance(rule, LineRange) and rule.children:
                extract_from_rules([rule.children.rule])
            elif isinstance(rule, PredefinedSplit) and rule.children:
                extract_from_rules([rule.children.rule])

    extract_from_rules(template.chunks)
    return patterns


async def process_documents():
    """Main async function to process 5 random documents."""

    # Paths
    txt_dir = Path(__file__).parent.parent / "extracted_samples" / "txt"
    data_dir = Path(__file__).parent / "data" / "chunker_output"
    registry_path = data_dir / "regex_registry.json"

    # Ensure directories exist
    data_dir.mkdir(parents=True, exist_ok=True)

    print("=" * 70)
    print("AGENTIC CHUNKER BATCH TEST")
    print("=" * 70)
    print()

    # Initialize components
    settings = Settings()
    print(f"Model: {settings.MODEL_NAME}")
    print(f"Batch size: {settings.BATCH_SIZE}")
    print(f"Data dir: {data_dir}")
    print()

    # Get random files
    txt_files = get_random_txt_files(txt_dir, count=5)
    print(f"Selected {len(txt_files)} random files:")
    for f in txt_files:
        print(f"  - {f.name}")
    print()

    # Read file contents
    texts = []
    file_names = []
    for txt_file in txt_files:
        content = txt_file.read_text(encoding="utf-8", errors="replace")
        texts.append(content)
        file_names.append(txt_file.name)

    # Initialize client and registry
    client = ChunkingClient(settings)
    registry = RegexRegistry(persistence_path=registry_path)

    # Process batch
    print("Starting batch generation...")
    batch_start = time.perf_counter()

    try:
        results: list[GenerationResult] = await client.generate_batch(texts)
    finally:
        await client.close()

    batch_elapsed = time.perf_counter() - batch_start

    print(f"Batch completed in {batch_elapsed:.2f}s")
    print()

    # Process each result
    print("-" * 70)
    print("RESULTS")
    print("-" * 70)

    successful = 0
    total_chunks = 0
    total_tokens = 0

    for i, (file_name, text, result) in enumerate(zip(file_names, texts, results)):
        print(f"\n[{i+1}] {file_name}")
        print(f"    Latency: {result.latency_ms:.0f}ms")
        print(f"    Tokens: {result.tokens_used}")

        if result.error:
            print(f"    ERROR: {result.error}")
            continue

        if result.template is None:
            print(f"    ERROR: No template returned")
            continue

        # Describe template
        template_desc = describe_template(result.template)
        print(f"    Template: {template_desc}")

        # Execute chunking
        try:
            executor = ChunkingExecutor(result.template, regex_registry=registry)
            chunks = executor.execute(text)
            print(f"    Chunks: {len(chunks)}")
            total_chunks += len(chunks)
        except Exception as e:
            print(f"    Execution error: {e}")
            chunks = []

        # Save document
        try:
            doc_id = generate_doc_id()
            save_document(data_dir, doc_id, text, result.template, chunks)
            print(f"    Saved: {doc_id}")
        except Exception as e:
            print(f"    Save error: {e}")

        # Record patterns in registry
        patterns = extract_patterns(result.template)
        if patterns:
            registry.record_patterns(patterns)
            print(f"    Patterns recorded: {len(patterns)}")

        successful += 1
        total_tokens += result.tokens_used

    # Summary
    print()
    print("=" * 70)
    print("SUMMARY")
    print("=" * 70)
    print(f"Total batch time: {batch_elapsed:.2f}s")
    print(f"Successful: {successful}/{len(results)}")
    print(f"Total chunks: {total_chunks}")
    print(f"Total tokens: {total_tokens}")

    # Show learned presets
    presets = registry.get_learned_presets()
    if presets:
        print(f"\nLearned presets in registry:")
        for preset in presets:
            print(f"  [{preset['number']}] {preset['pattern'][:50]}... (used {preset['usage_count']}x)")
    else:
        print(f"\nNo presets have reached promotion threshold yet.")

    print()


if __name__ == "__main__":
    asyncio.run(process_documents())
