from __future__ import annotations

import dataclasses
import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from ..core.models import ChunkingTemplate


def generate_doc_id() -> str:
    """Creates a new doc_id with current timestamp + uuid."""
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    short_uuid = uuid.uuid4().hex[:8]
    return f"{timestamp}_{short_uuid}"


def _count_chunks_recursive(chunks: list[dict[str, Any]]) -> int:
    """Count chunks recursively, including all descendants."""
    total = 0
    for chunk in chunks:
        total += 1
        total += _count_chunks_recursive(chunk.get("children", []))
    return total


def _flatten_chunks_recursive(chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Flatten nested chunks into depth-first order for API/UI consumption."""
    flat: list[dict[str, Any]] = []
    for chunk in chunks:
        item = dict(chunk)
        item.pop("children", None)
        flat.append(item)
        flat.extend(_flatten_chunks_recursive(chunk.get("children", [])))
    return flat


def save_document(
    data_dir: Path,
    doc_id: str,
    original_text: str,
    template: ChunkingTemplate,
    chunks: list,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
) -> Path:
    """
    Save document artifacts to disk.

    Creates the directory `data_dir / doc_id` and writes three files:
    - {doc_id}_original.txt — raw input text
    - {doc_id}_template.json — the ChunkingTemplate serialized
    - {doc_id}_chunks.json — executor output with all chunks

    Returns the directory path.
    """
    doc_dir = data_dir / doc_id
    doc_dir.mkdir(parents=True, exist_ok=True)

    # Write original text
    original_path = doc_dir / f"{doc_id}_original.txt"
    original_path.write_text(original_text, encoding="utf-8")

    # Write template JSON (use mode='json' for proper enum serialization)
    template_path = doc_dir / f"{doc_id}_template.json"
    template_path.write_text(
        json.dumps(template.model_dump(mode="json"), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    # Write chunks JSON
    chunks_path = doc_dir / f"{doc_id}_chunks.json"
    serialized_chunks = [dataclasses.asdict(chunk) for chunk in chunks]
    chunks_data = {
        "doc_id": doc_id,
        "total_chunks": _count_chunks_recursive(serialized_chunks),
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "chunks": serialized_chunks,
    }
    chunks_path.write_text(
        json.dumps(chunks_data, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    return doc_dir


def load_document(data_dir: Path, doc_id: str) -> dict:
    """
    Load document artifacts from disk.

    Returns a dict with keys: doc_id, original_text, template, chunks.
    Template is returned as raw dict (not reconstructed model).

    Raises FileNotFoundError if the document directory doesn't exist.
    """
    doc_dir = data_dir / doc_id

    if not doc_dir.exists():
        raise FileNotFoundError(f"Document directory not found: {doc_dir}")

    # Read original text
    original_path = doc_dir / f"{doc_id}_original.txt"
    original_text = original_path.read_text(encoding="utf-8")

    # Read template JSON
    template_path = doc_dir / f"{doc_id}_template.json"
    template = json.loads(template_path.read_text(encoding="utf-8"))

    # Read chunks JSON
    chunks_path = doc_dir / f"{doc_id}_chunks.json"
    chunks_data = json.loads(chunks_path.read_text(encoding="utf-8"))
    nested_chunks = chunks_data["chunks"]
    flat_chunks = _flatten_chunks_recursive(nested_chunks)

    return {
        "doc_id": doc_id,
        "original_text": original_text,
        "template": template,
        "chunks": flat_chunks,
        "total_chunks": _count_chunks_recursive(nested_chunks),
        "input_tokens": chunks_data.get("input_tokens"),
        "output_tokens": chunks_data.get("output_tokens"),
    }


def list_documents(data_dir: Path) -> list[dict]:
    """
    List all documents in the data directory.

    Returns a list of dicts with keys: doc_id, created.
    Sorted by created descending (newest first).

    Parses YYYYMMDD_HHMMSS from the doc_id to create a datetime string.
    """
    if not data_dir.exists():
        return []

    documents = []

    for item in data_dir.iterdir():
        if item.is_dir():
            doc_id = item.name
            # Parse timestamp from doc_id (format: YYYYMMDD_HHMMSS_{uuid})
            try:
                timestamp_str = "_".join(doc_id.split("_")[:2])
                created_dt = datetime.strptime(timestamp_str, "%Y%m%d_%H%M%S")
                created = created_dt.isoformat()
            except (ValueError, IndexError):
                # If parsing fails, use None or skip
                created = None

            documents.append({
                "doc_id": doc_id,
                "created": created,
            })

    # Sort by created descending (newest first), with None values last
    documents.sort(
        key=lambda x: x["created"] if x["created"] else "",
        reverse=True,
    )

    return documents
