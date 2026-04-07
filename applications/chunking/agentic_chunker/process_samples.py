#!/usr/bin/env python3
"""Process 10 sample documents through the agentic chunker LLM pipeline.

Sends each document to the LLM, gets a ChunkingTemplate, validates,
executes, and saves results.
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
import sys
import time
from pathlib import Path

# Ensure the package is importable as agentic_chunker
sys.path.insert(0, str(Path(__file__).parent.parent))

from agentic_chunker.core.executor import ChunkingExecutor
from agentic_chunker.core.models import ChunkingTemplate
from agentic_chunker.llm.client import ChunkingClient, GenerationResult
from agentic_chunker.llm.regex_registry import RegexRegistry
from agentic_chunker.storage.persistence import generate_doc_id, save_document
from agentic_chunker.storage.settings import Settings

# 10 diverse samples — different projects, companies, styles
SAMPLE_FILES = [
    "10000442473_v1_Saturn_NDA.txt",
    "10000438678_v1_Amphora_NDA_IK.txt",
    "10000438709_v1_Project_Colosseum_NDA.txt",
    "10000438745_v1_Project_APOLLO_-_NDA.txt",
    "10000438759_v1_Project_Eagle_-_Master_NDA_(20150629).txt",
    "10000438827_v1_Project_Storm_NDA.txt",
    "10000438867_v1_NDA_July_2015_Wood.txt",
    "10000590397_v1_Project_TITAN_NDA.txt",
    "10000864996_v1_Project_Wolf_-_NDA.txt",
    "10000563513_v1_151110_Pflege_NDA_Projekt_Care_clean.txt",
]


def print_chunk_tree(chunks: list, max_preview: int = 60) -> None:
    """Print chunks as a visual tree."""
    for c in chunks:
        indent = "  " * c.depth
        ct = c.chunk_type or "(none)"
        preview = c.content[:max_preview].replace("\n", " | ")
        if len(c.content) > max_preview:
            preview += "..."
        print(f"  {indent}[{c.hierarchy_path}] {ct:8s} L{c.start_line}-{c.end_line}  {preview}")


def iter_chunk_tree(chunks: list) -> list:
    """Flatten a chunk forest in depth-first order."""
    flat = []
    for chunk in chunks:
        flat.append(chunk)
        if chunk.children:
            flat.extend(iter_chunk_tree(chunk.children))
    return flat


def extract_regex_patterns(template: ChunkingTemplate) -> list[str]:
    """Extract all regex patterns used in a template for the registry."""
    patterns = []
    for rule in template.chunks:
        if hasattr(rule, "pattern"):
            patterns.append(rule.pattern)
        if hasattr(rule, "children") and rule.children:
            child = rule.children.rule
            if hasattr(child, "pattern"):
                patterns.append(child.pattern)
    return patterns


async def process_one(
    client: ChunkingClient,
    registry: RegexRegistry,
    sample_path: Path,
    data_dir: Path,
    index: int,
) -> dict:
    """Process a single document and return a summary dict."""
    filename = sample_path.name
    text = sample_path.read_text(encoding="utf-8", errors="replace")
    line_count = len(text.split("\n"))

    print(f"\n{'='*72}")
    print(f"[{index+1}/10] {filename}")
    print(f"  Lines: {line_count}, Chars: {len(text)}")

    # Get learned presets from registry
    learned = registry.get_learned_presets() or None

    # Generate template via LLM
    result: GenerationResult = await client.generate(text, learned_presets=learned)

    if result.error:
        print(f"  ERROR: {result.error}")
        return {"file": filename, "status": "error", "error": result.error}

    if result.template is None:
        print(f"  ERROR: No template returned")
        return {"file": filename, "status": "error", "error": "no template"}

    template = result.template

    # Record patterns in registry
    patterns = extract_regex_patterns(template)
    if patterns:
        registry.record_patterns(patterns)

    # Execute template
    executor = ChunkingExecutor(template, regex_registry=registry)
    chunks = executor.execute(text)
    all_chunks = iter_chunk_tree(chunks)

    # Count types
    type_counts: dict[str, int] = {}
    for c in all_chunks:
        ct = c.chunk_type or "(none)"
        type_counts[ct] = type_counts.get(ct, 0) + 1
    heading_chunk_count = sum(1 for c in all_chunks if c.heading_line_count > 0)

    # Save
    doc_id = generate_doc_id()
    doc_dir = save_document(
        data_dir, doc_id, text, template, chunks,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
    )

    # Print results
    print(f"  Template generated in {result.latency_ms:.0f}ms ({result.attempts} attempt(s))")
    print(f"  Tokens: {result.input_tokens} in / {result.output_tokens} out")
    print(f"  Chunks: {len(chunks)} total, types: {type_counts}")
    if result.validation_errors:
        print(f"  Validation warnings: {len(result.validation_errors)}")
        for e in result.validation_errors:
            print(f"    - {e.rule_name}: {e.message[:80]}")

    print(f"\n  Template:")
    print(f"  {json.dumps(template.model_dump(mode='json'), indent=2)[:500]}")

    print(f"\n  Chunk tree:")
    print_chunk_tree(chunks)

    print(f"\n  Saved to: {doc_dir}")

    return {
        "file": filename,
        "status": "ok",
        "doc_id": doc_id,
        "lines": line_count,
        "chunks": len(chunks),
        "type_counts": type_counts,
        "tokens_in": result.input_tokens,
        "tokens_out": result.output_tokens,
        "latency_ms": result.latency_ms,
        "attempts": result.attempts,
        "heading_chunk_count": heading_chunk_count,
        "has_headings": heading_chunk_count > 0,
    }


async def main() -> None:
    samples_dir = Path(__file__).parent / "data" / "samples"
    data_dir = Path(__file__).parent / "data" / "chunker_output"
    registry_path = data_dir / "_regex_registry.json"

    settings = Settings()
    client = ChunkingClient(settings=settings)
    registry = RegexRegistry(persistence_path=registry_path)

    print("#" * 72)
    print("#  AGENTIC CHUNKER — Process 10 Samples")
    print(f"#  Model: {settings.MODEL_NAME}")
    print(f"#  Endpoint: {settings.AZURE_OPENAI_ENDPOINT or settings.OPENAI_API_BASE or 'OpenAI'}")
    print("#" * 72)

    results = []
    start = time.perf_counter()

    for i, filename in enumerate(SAMPLE_FILES):
        sample_path = samples_dir / filename
        if not sample_path.exists():
            print(f"\n[{i+1}/10] SKIP: {filename} (file not found)")
            results.append({"file": filename, "status": "skip"})
            continue

        summary = await process_one(client, registry, sample_path, data_dir, i)
        results.append(summary)

    elapsed = time.perf_counter() - start

    # Print summary
    print(f"\n\n{'='*72}")
    print("SUMMARY")
    print(f"{'='*72}")
    ok = [r for r in results if r["status"] == "ok"]
    errors = [r for r in results if r["status"] == "error"]
    skips = [r for r in results if r["status"] == "skip"]

    print(f"Processed: {len(ok)}/{len(results)} ({len(errors)} errors, {len(skips)} skipped)")
    print(f"Total time: {elapsed:.1f}s")

    if ok:
        total_in = sum(r["tokens_in"] for r in ok)
        total_out = sum(r["tokens_out"] for r in ok)
        total_chunks = sum(r["chunks"] for r in ok)
        with_headings = sum(1 for r in ok if r.get("has_headings"))
        total_heading_chunks = sum(r.get("heading_chunk_count", 0) for r in ok)

        print(f"Total tokens: {total_in} in / {total_out} out")
        print(f"Total chunks produced: {total_chunks}")
        print(f"Docs with heading metadata: {with_headings}/{len(ok)}")
        print(f"Chunks with heading metadata: {total_heading_chunks}")

        # Price estimate
        input_price = total_in * settings.INPUT_TOKEN_PRICE_PER_MILLION / 1_000_000
        output_price = total_out * settings.OUTPUT_TOKEN_PRICE_PER_MILLION / 1_000_000
        print(f"Estimated cost: ${input_price + output_price:.4f}")

        print(f"\n{'File':<55} {'Chunks':>6} {'Heading':>7} {'ms':>7}")
        print("-" * 80)
        for r in ok:
            h = r.get("heading_chunk_count", 0)
            print(f"{r['file'][:54]:<55} {r['chunks']:>6} {h:>7} {r['latency_ms']:>7.0f}")

    # Learned patterns
    learned = registry.get_learned_presets()
    if learned:
        print(f"\nLearned patterns ({len(learned)}):")
        for p in learned:
            print(f"  [{p['number']}] {p['pattern']} (used {p['usage_count']}x)")

    await client.close()


if __name__ == "__main__":
    asyncio.run(main())
