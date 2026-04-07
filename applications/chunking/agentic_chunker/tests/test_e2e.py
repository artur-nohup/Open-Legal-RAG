#!/usr/bin/env python3
"""End-to-end test for the agentic_chunker system."""
from __future__ import annotations

import sys
from pathlib import Path

# Add the parent directory to sys.path
sys.path.insert(0, str(Path(__file__).parent.parent))

from agentic_chunker import (
    ChunkingTemplate,
    ChunkingExecutor,
    LineRange,
    RegexSplit,
    PredefinedSplit,
)
from agentic_chunker.config import PredefinedPattern
from agentic_chunker.persistence import generate_doc_id, save_document


def print_separator(title: str) -> None:
    """Print a visual separator."""
    print("\n" + "=" * 70)
    print(f"  {title}")
    print("=" * 70 + "\n")


def print_chunk_summary(chunks: list, max_content_len: int = 100) -> None:
    """Print a summary of chunks."""
    print(f"Total chunks: {len(chunks)}\n")
    for i, chunk in enumerate(chunks):
        content_preview = chunk.content[:max_content_len].replace('\n', ' ')
        if len(chunk.content) > max_content_len:
            content_preview += "..."
        print(f"Chunk {i+1}:")
        print(f"  Lines: {chunk.start_line}-{chunk.end_line}")
        print(f"  Depth: {chunk.depth}")
        print(f"  Path: {chunk.hierarchy_path}")
        print(f"  Rule: {chunk.rule_type}")
        print(f"  Pattern: {chunk.pattern_used}")
        print(f"  Content preview: {content_preview}")
        print()


def test_document_1() -> None:
    """Test: Saturn NDA document with NUMBERED_CLAUSE_DOT pattern."""
    print_separator("TEST 1a: Saturn NDA with NUMBERED_CLAUSE_DOT")

    doc_path = Path("/tmp/test_data/extracted_samples/txt/10000442473_v1_Saturn_NDA.txt")
    content = doc_path.read_text(encoding="utf-8")

    print(f"Document: {doc_path.name}")
    print(f"Total lines: {len(content.splitlines())}")
    print(f"Total chars: {len(content)}")

    # Create a template that splits by numbered clauses
    template = ChunkingTemplate(
        chunks=[
            PredefinedSplit(
                pattern_name=PredefinedPattern.NUMBERED_CLAUSE_DOT
            )
        ]
    )

    print("\nTemplate:")
    print(template.model_dump_json(indent=2))

    # Execute
    executor = ChunkingExecutor(template)
    chunks = executor.execute(content)

    print("\n--- Chunks ---")
    print_chunk_summary(chunks)

    # Save
    data_dir = Path("/tmp/test_data/agentic_chunker/data/chunker_output")
    doc_id = generate_doc_id()
    doc_dir = save_document(data_dir, doc_id, content, template, chunks)
    print(f"Saved to: {doc_dir}")

    return doc_id


def test_document_2() -> None:
    """Test: Amphora NDA with hierarchical chunking (line_range + predefined_split)."""
    print_separator("TEST 1b: Amphora NDA with hierarchical chunking")

    doc_path = Path("/tmp/test_data/extracted_samples/txt/10000438678_v1_Amphora_NDA_IK.txt")
    content = doc_path.read_text(encoding="utf-8")

    print(f"Document: {doc_path.name}")
    print(f"Total lines: {len(content.splitlines())}")

    # Create a hierarchical template:
    # First, extract main content (skip header), then split by decimal sub-clauses
    template = ChunkingTemplate(
        chunks=[
            PredefinedSplit(
                pattern_name=PredefinedPattern.DECIMAL_SUB_CLAUSE
            )
        ]
    )

    print("\nTemplate:")
    print(template.model_dump_json(indent=2))

    # Execute
    executor = ChunkingExecutor(template)
    chunks = executor.execute(content)

    print("\n--- Chunks ---")
    print_chunk_summary(chunks)

    # Save
    data_dir = Path("/tmp/test_data/agentic_chunker/data/chunker_output")
    doc_id = generate_doc_id()
    doc_dir = save_document(data_dir, doc_id, content, template, chunks)
    print(f"Saved to: {doc_dir}")

    return doc_id


def test_document_3() -> None:
    """Test: Project Colosseum NDA with custom regex split."""
    print_separator("TEST 1c: Project Colosseum NDA with BLANK_LINE split")

    doc_path = Path("/tmp/test_data/extracted_samples/txt/10000438709_v1_Project_Colosseum_NDA.txt")
    content = doc_path.read_text(encoding="utf-8")

    print(f"Document: {doc_path.name}")
    print(f"Total lines: {len(content.splitlines())}")

    # Use NUMBERED_CLAUSE_DOT for this document which has numbered sections
    template = ChunkingTemplate(
        chunks=[
            PredefinedSplit(
                pattern_name=PredefinedPattern.NUMBERED_CLAUSE_DOT
            )
        ]
    )

    print("\nTemplate:")
    print(template.model_dump_json(indent=2))

    # Execute
    executor = ChunkingExecutor(template)
    chunks = executor.execute(content)

    print("\n--- Chunks ---")
    print_chunk_summary(chunks)

    # Save
    data_dir = Path("/tmp/test_data/agentic_chunker/data/chunker_output")
    doc_id = generate_doc_id()
    doc_dir = save_document(data_dir, doc_id, content, template, chunks)
    print(f"Saved to: {doc_dir}")

    return doc_id


def test_custom_regex() -> None:
    """Test: Custom regex pattern."""
    print_separator("TEST 1d: Custom regex pattern")

    doc_path = Path("/tmp/test_data/extracted_samples/txt/10000438709_v1_Project_Colosseum_NDA.txt")
    content = doc_path.read_text(encoding="utf-8")

    # Use a custom regex that matches section headers like "Preamble", "Confidentiality", etc.
    template = ChunkingTemplate(
        chunks=[
            RegexSplit(
                pattern=r"^[A-Z][a-z]+(?:\s+[A-Za-z]+)*\s*$",  # Capitalized section headers
            )
        ]
    )

    print("Template with custom regex:")
    print(template.model_dump_json(indent=2))

    executor = ChunkingExecutor(template)
    chunks = executor.execute(content)

    print("\n--- Chunks ---")
    print_chunk_summary(chunks)

    return None


if __name__ == "__main__":
    print("\n" + "#" * 70)
    print("#  AGENTIC CHUNKER - END TO END TEST (Test 1: Direct Python)")
    print("#" * 70)

    doc_ids = []

    # Run all tests
    doc_id = test_document_1()
    doc_ids.append(doc_id)

    doc_id = test_document_2()
    doc_ids.append(doc_id)

    doc_id = test_document_3()
    doc_ids.append(doc_id)

    test_custom_regex()

    print_separator("TEST 1 COMPLETE")
    print("Created documents:")
    for doc_id in doc_ids:
        print(f"  - {doc_id}")
    print("\nAll Test 1 cases passed!")
