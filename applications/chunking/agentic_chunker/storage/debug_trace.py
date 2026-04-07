"""Local debug tracer for chunking pipeline internals.

Controlled by CHUNKING_DEBUG_DIR env var. When unset/empty, all methods are no-ops.
Each document gets its own subdirectory with sequentially numbered JSON/text files.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def _safe_json(obj: Any) -> str:
    return json.dumps(obj, indent=2, ensure_ascii=False, default=str)


class DebugTracer:
    """Per-document debug tracer that writes intermediate artifacts to disk."""

    def __init__(self, base_dir: str, doc_id: str) -> None:
        if not base_dir:
            self._dir: Path | None = None
            return
        ts = time.strftime("%Y%m%d_%H%M%S")
        safe_id = doc_id.replace("/", "_").replace("\\", "_")
        self._dir = Path(base_dir) / f"{safe_id}_{ts}"
        self._dir.mkdir(parents=True, exist_ok=True)
        self._seq = 0
        self._start = time.perf_counter()
        logger.info("Debug trace enabled: %s", self._dir)

    @property
    def enabled(self) -> bool:
        return self._dir is not None

    def _next(self, name: str, ext: str = "json") -> Path:
        self._seq += 1
        return self._dir / f"{self._seq:02d}_{name}.{ext}"

    def _write(self, name: str, content: str, ext: str = "json") -> None:
        if not self._dir:
            return
        try:
            path = self._next(name, ext)
            path.write_text(content, encoding="utf-8")
        except Exception:
            logger.warning("Debug trace write failed for %s", name, exc_info=True)

    # --- Document input ---

    def write_input(self, text: str) -> None:
        self._write("input", text, ext="txt")

    # --- LLM calls ---

    def write_llm_request(self, stage: str, messages: list[dict], kwargs: dict | None = None) -> None:
        self._write(f"llm_request_{stage}", _safe_json({
            "stage": stage,
            "model": (kwargs or {}).get("model"),
            "reasoning_effort": (kwargs or {}).get("reasoning_effort"),
            "message_count": len(messages),
            "messages": [
                {"role": m.get("role"), "content_length": len(m.get("content", ""))}
                for m in messages
            ],
        }))

    def write_llm_response(self, stage: str, content: str | None, usage: dict | None = None,
                           reasoning: str | None = None) -> None:
        self._write(f"llm_response_{stage}", _safe_json({
            "stage": stage,
            "usage": usage,
            "content_length": len(content) if content else 0,
            "content": content,
            "reasoning_preview": reasoning[:2000] if reasoning else None,
        }))

    # --- Template & validation ---

    def write_template(self, stage: str, template_dict: dict) -> None:
        self._write(f"template_{stage}", _safe_json(template_dict))

    def write_validation(self, stage: str, passed: bool, errors: list) -> None:
        self._write(f"validation_{stage}", _safe_json({
            "passed": passed,
            "error_count": len(errors),
            "errors": [str(e) for e in errors[:50]],
        }))

    # --- Executor chunks ---

    def write_chunks(self, stage: str, chunks: list[dict]) -> None:
        self._write(f"chunks_{stage}", _safe_json({
            "stage": stage,
            "chunk_count": len(chunks),
            "chunks": [
                {
                    "chunk_type": c.get("chunk_type"),
                    "start_line": c.get("start_line"),
                    "end_line": c.get("end_line"),
                    "depth": c.get("depth"),
                    "hierarchy_path": c.get("hierarchy_path"),
                    "char_count": len(c.get("content", "")),
                    "content": c.get("content"),
                    "rule_type": c.get("rule_type"),
                    "pattern_used": c.get("pattern_used"),
                }
                for c in chunks
            ],
        }))

    # --- Rechunker ---

    def write_rechunk_targets(self, round_num: int, targets: list[dict]) -> None:
        self._write(f"rechunk_round{round_num}_targets", _safe_json({
            "round": round_num,
            "target_count": len(targets),
            "targets": targets,
        }))

    def write_rechunk_result(self, round_num: int, hierarchy_path: str,
                             sub_template: dict | None, local_chunks: list[dict] | None,
                             error: str | None = None) -> None:
        self._write(f"rechunk_round{round_num}_{hierarchy_path.replace('.', '_')}", _safe_json({
            "round": round_num,
            "hierarchy_path": hierarchy_path,
            "error": error,
            "sub_template": sub_template,
            "local_chunk_count": len(local_chunks) if local_chunks else 0,
            "local_chunks": [
                {
                    "chunk_type": c.get("chunk_type"),
                    "start_line": c.get("start_line"),
                    "end_line": c.get("end_line"),
                    "char_count": len(c.get("content", "")),
                }
                for c in (local_chunks or [])
            ],
        }))

    def write_rechunk_patches(self, round_num: int, patches: list[dict]) -> None:
        self._write(f"rechunk_round{round_num}_patches", _safe_json({
            "round": round_num,
            "patch_count": len(patches),
            "patches": patches,
        }))

    # --- Final output ---

    def write_final(self, template_dict: dict, chunks: list[dict], extra: dict | None = None) -> None:
        elapsed = time.perf_counter() - self._start if self._start else 0
        summary = {
            "elapsed_seconds": round(elapsed, 2),
            "final_chunk_count": len(chunks),
            **(extra or {}),
        }
        self._write("final_template", _safe_json(template_dict))
        self._write("final_chunks", _safe_json({
            "chunk_count": len(chunks),
            "chunks": [
                {
                    "chunk_type": c.get("chunk_type"),
                    "start_line": c.get("start_line"),
                    "end_line": c.get("end_line"),
                    "depth": c.get("depth"),
                    "hierarchy_path": c.get("hierarchy_path"),
                    "char_count": len(c.get("content", "")),
                    "content": c.get("content"),
                }
                for c in chunks
            ],
        }))
        self._write("summary", _safe_json(summary))


def create_tracer(doc_id: str, debug_dir: str = "") -> DebugTracer:
    """Factory that creates a tracer. Pass debug_dir from settings or env."""
    return DebugTracer(debug_dir, doc_id)
