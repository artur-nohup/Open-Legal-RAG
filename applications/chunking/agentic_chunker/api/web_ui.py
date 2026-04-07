from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from ..core.config import CHUNK_TYPE_REGISTRY
from ..storage.persistence import list_documents, load_document
from ..storage.settings import settings

router = APIRouter(prefix="/ui")

# Templates directory is now one level up from api/
templates_dir = Path(__file__).parent.parent / "templates"
templates = Jinja2Templates(directory=templates_dir)

# 8-color palette for chunk highlighting (used in legend / chunk table)
COLORS = [
    "#4361ee",
    "#e63946",
    "#2a9d8f",
    "#e9c46a",
    "#f4a261",
    "#264653",
    "#7209b7",
    "#fb8500",
]

# Depth-based colors: 10 high-contrast standard colors for hierarchy levels.
DEPTH_COLORS = [
    "#2563eb",  # depth 0 – blue
    "#16a34a",  # depth 1 – green
    "#ea580c",  # depth 2 – orange
    "#9333ea",  # depth 3 – purple
    "#dc2626",  # depth 4 – red
    "#0891b2",  # depth 5 – cyan
    "#db2777",  # depth 6 – pink
    "#ca8a04",  # depth 7 – yellow
    "#4f46e5",  # depth 8 – indigo
    "#059669",  # depth 9 – emerald
]

# Per-depth background tint layers (RGBA).  These are *stacked* —
# a line at depth 2 gets depth-0 + depth-1 + depth-2 tints combined,
# making deeper nesting progressively more saturated.
DEPTH_BG_LAYERS = [
    "rgba(37,99,235,0.06)",    # depth 0 – blue
    "rgba(22,163,74,0.06)",    # depth 1 – green
    "rgba(234,88,12,0.06)",    # depth 2 – orange
    "rgba(147,51,234,0.06)",   # depth 3 – purple
    "rgba(220,38,38,0.06)",    # depth 4 – red
    "rgba(8,145,178,0.06)",    # depth 5 – cyan
    "rgba(219,39,119,0.06)",   # depth 6 – pink
    "rgba(202,138,4,0.06)",    # depth 7 – yellow
    "rgba(79,70,229,0.06)",    # depth 8 – indigo
    "rgba(5,150,105,0.06)",    # depth 9 – emerald
]

# Chunk type colors: distinct colors for semantic chunk types
CHUNK_TYPE_COLORS = {
    "HEADER": "#3b82f6",      # blue
    "TABLE_OF_CONTENT": "#0ea5e9",  # sky
    "FOOTER": "#6b7280",      # gray
    "PREAMBLE": "#8b5cf6",    # violet
    "DEFINITIONS": "#06b6d4", # cyan
    "BODY": "#22c55e",        # green
    "SIGNATURE": "#f97316",   # orange
    "SCHEDULE": "#ec4899",    # pink
    "BOILERPLATE": "#a3a3a3", # neutral gray
}

# Default color for unknown chunk types
DEFAULT_CHUNK_TYPE_COLOR = "#9ca3af"


@router.get("", response_class=HTMLResponse)
async def document_list(request: Request):
    """Display list of all processed documents."""
    documents = list_documents(settings.DATA_DIR)
    return templates.TemplateResponse(
        "document_list.html",
        {"request": request, "documents": documents},
    )


@router.get("/documents/{doc_id}", response_class=HTMLResponse)
async def document_detail(request: Request, doc_id: str):
    """Display detailed view of a single document with highlighted chunks."""
    doc_data = load_document(settings.DATA_DIR, doc_id)

    chunks = doc_data.get("chunks", [])

    # Flatten the chunk tree: recursively collect all chunks including nested children
    flat_chunks: list[dict] = []

    def _flatten(chunk_list: list[dict]) -> None:
        for chunk in chunk_list:
            flat_chunks.append(chunk)
            children = chunk.get("children", [])
            if children:
                _flatten(children)

    _flatten(chunks)

    # Build line_layers: for each line, collect ALL chunks that cover it
    line_layers: dict[int, list[dict]] = {}
    max_depth = 0

    # Collect unique chunk types used in this document
    chunk_types_used: set[str] = set()

    for i, chunk in enumerate(flat_chunks):
        start_line = chunk.get("start_line", 0)
        end_line = chunk.get("end_line", 0)
        depth = chunk.get("depth", 0)
        chunk_type = chunk.get("chunk_type")
        max_depth = max(max_depth, depth)

        if chunk_type:
            chunk_types_used.add(chunk_type)

        for line_num in range(start_line, end_line + 1):
            if line_num not in line_layers:
                line_layers[line_num] = []
            line_layers[line_num].append({
                "chunk_index": i,
                "depth": depth,
                "hierarchy_path": chunk.get("hierarchy_path", ""),
                "rule_type": chunk.get("rule_type", ""),
                "chunk_type": chunk_type,
            })

    # Sort each line's layers by depth (shallowest first) and deduplicate by depth
    for line_num in line_layers:
        line_layers[line_num].sort(key=lambda x: x["depth"])
        seen_depths: set[int] = set()
        unique: list[dict] = []
        for layer in line_layers[line_num]:
            if layer["depth"] not in seen_depths:
                seen_depths.add(layer["depth"])
                unique.append(layer)
        line_layers[line_num] = unique

    # ------------------------------------------------------------------
    # Build per-depth chunk boundary info so the template can show a
    # small gap (margin) at the top/bottom of each chunk's bar.
    # ------------------------------------------------------------------
    chunk_ranges: dict[tuple[int, int], tuple[int, int]] = {}
    for i, chunk in enumerate(flat_chunks):
        depth = chunk.get("depth", 0)
        start = chunk.get("start_line", 0)
        end = chunk.get("end_line", 0)
        chunk_ranges[(depth, i)] = (start, end)

    # Split original text into lines
    original_text = doc_data.get("original_text", "")
    lines = original_text.split("\n")

    # Create annotated lines with depth-bar info and cumulative background.
    annotated_lines = []
    for idx, line_text in enumerate(lines):
        line_number = idx + 1  # 1-indexed
        layers = line_layers.get(line_number, [])

        # --- depth bar info per slot (0 .. max_depth) -----------------
        # Each slot can be: None (empty), or a dict with position info
        # ("first", "last", "mid", "only") so the template can add a
        # small gap between consecutive chunks at the same depth.
        bars: list[dict | None] = []
        for d in range(max_depth + 1):
            layer = None
            for l in layers:
                if l["depth"] == d:
                    layer = l
                    break
            if layer is None:
                bars.append(None)
                continue
            ci = layer["chunk_index"]
            start, end = chunk_ranges.get((d, ci), (line_number, line_number))
            if start == end:
                pos = "only"
            elif line_number == start:
                pos = "first"
            elif line_number == end:
                pos = "last"
            else:
                pos = "mid"
            bars.append({
                "pos": pos,
                "depth": d,
                "chunk_index": ci,
                "hierarchy_path": layer.get("hierarchy_path", ""),
                "chunk_type": layer.get("chunk_type"),
            })

        # --- cumulative background shading ----------------------------
        # Stack tint layers for every active depth so deeper = darker.
        active_depths = sorted({l["depth"] for l in layers})
        bg_layers = []
        for d in active_depths:
            bg_layers.append(DEPTH_BG_LAYERS[d % len(DEPTH_BG_LAYERS)])

        # Determine chunk boundary type for divider styling:
        # - "major" = depth-0 chunk starts (strong divider)
        # - "minor" = depth-1+ chunk starts without depth-0 start (lighter divider)
        # - None = not a chunk boundary
        starts_at_depth = [
            b["depth"] for b in bars
            if b is not None and b["pos"] in ("first", "only")
        ]
        if 0 in starts_at_depth:
            boundary_type = "major"
        elif starts_at_depth:
            boundary_type = "minor"
        else:
            boundary_type = None

        # Get chunk type for this line (from deepest active chunk with a type)
        line_chunk_type = None
        for layer in reversed(layers):  # Start from deepest
            if layer.get("chunk_type"):
                line_chunk_type = layer["chunk_type"]
                break

        annotated_lines.append({
            "number": line_number,
            "text": line_text,
            "layers": layers,
            "bars": bars,
            "bg_layers": bg_layers,
            "boundary_type": boundary_type,
            "chunk_type": line_chunk_type,
        })

    # Build top-level chunks (depth 0) for legend
    top_level_chunks = []
    for i, chunk in enumerate(flat_chunks):
        if chunk.get("depth", 0) == 0:
            # Create a short label from hierarchy path or content preview
            hierarchy_path = chunk.get("hierarchy_path", "")
            content = chunk.get("content", "")
            chunk_type = chunk.get("chunk_type")
            if hierarchy_path:
                label = hierarchy_path
            elif content:
                # First 40 chars of first line
                first_line = content.split("\n")[0][:40]
                label = first_line + ("..." if len(content.split("\n")[0]) > 40 else "")
            else:
                label = f"Chunk {i + 1}"
            top_level_chunks.append({
                "index": i,
                "label": label,
                "start_line": chunk.get("start_line", 0),
                "end_line": chunk.get("end_line", 0),
                "chunk_type": chunk_type,
            })

    # Build chunk types legend data
    chunk_types_legend = []
    for ct in sorted(chunk_types_used):
        chunk_types_legend.append({
            "type": ct,
            "description": CHUNK_TYPE_REGISTRY.get(ct, ""),
            "color": CHUNK_TYPE_COLORS.get(ct, DEFAULT_CHUNK_TYPE_COLOR),
        })

    # Serialize template to JSON
    template_json = json.dumps(doc_data.get("template", {}), indent=2)

    # Token usage and cost calculation
    input_tokens = doc_data.get("input_tokens")
    output_tokens = doc_data.get("output_tokens")
    total_tokens = None
    input_cost = None
    output_cost = None
    total_cost = None

    if input_tokens is not None and output_tokens is not None:
        total_tokens = input_tokens + output_tokens
        # Calculate costs based on settings (price per million tokens)
        if settings.INPUT_TOKEN_PRICE_PER_MILLION > 0:
            input_cost = (input_tokens / 1_000_000) * settings.INPUT_TOKEN_PRICE_PER_MILLION
        if settings.OUTPUT_TOKEN_PRICE_PER_MILLION > 0:
            output_cost = (output_tokens / 1_000_000) * settings.OUTPUT_TOKEN_PRICE_PER_MILLION
        if input_cost is not None or output_cost is not None:
            total_cost = (input_cost or 0) + (output_cost or 0)

    return templates.TemplateResponse(
        "document_detail.html",
        {
            "request": request,
            "doc": doc_data,
            "annotated_lines": annotated_lines,
            "colors": COLORS,
            "depth_colors": DEPTH_COLORS,
            "chunk_type_colors": CHUNK_TYPE_COLORS,
            "template_json": template_json,
            "max_depth": max_depth,
            "top_level_chunks": top_level_chunks,
            "chunk_types_legend": chunk_types_legend,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": total_tokens,
            "input_cost": input_cost,
            "output_cost": output_cost,
            "total_cost": total_cost,
            "input_price_per_million": settings.INPUT_TOKEN_PRICE_PER_MILLION,
            "output_price_per_million": settings.OUTPUT_TOKEN_PRICE_PER_MILLION,
        },
    )
