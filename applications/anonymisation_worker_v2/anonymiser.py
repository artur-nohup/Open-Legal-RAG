"""Two-pass anonymisation orchestrator with context windows."""

from __future__ import annotations

import concurrent.futures
import logging
from collections import Counter
from typing import Any

from .entity_extractor import extract_entities, generate_cipher
from .fuzzy_matcher import (
    DEFAULT_FUZZY_THRESHOLD,
    apply_replacements,
    derive_company_variants,
    find_all_matches,
    resolve_overlaps,
)
from .llm_client import LLMRuntime
from .regex_patterns import apply_regex_redactions, find_regex_pii
from .text_utils import build_context_window, format_context_for_llm, sub_chunk_text

logger = logging.getLogger(__name__)

PROCESSING_VERSION = "2.0"
DEFAULT_PARALLEL_WORKERS = 4


class CipherMapper:
    """Cipher mapping: entity text → cipher, cipher → [texts]."""

    def __init__(self, *, generic_labels: bool = False):
        self._generic_labels = generic_labels
        self.text_to_cipher: dict[str, str] = {}
        self.cipher_to_texts: dict[str, list[str]] = {}
        self._counters: dict[str, int] = {}

    def _generate_cipher(self, entity_type: str) -> str:
        normalized_type = entity_type.upper()
        if normalized_type == "COURT":
            return "COURT"
        if self._generic_labels:
            return normalized_type
        return generate_cipher(normalized_type, self._counters)

    def get_or_assign(self, entity_text: str, entity_type: str, suggested_cipher: str | None = None) -> str:
        """Get existing cipher for text, or assign a new one."""
        if entity_text in self.text_to_cipher:
            return self.text_to_cipher[entity_text]

        if self._generic_labels:
            cipher = self._generate_cipher(entity_type)
        elif suggested_cipher and suggested_cipher in self.cipher_to_texts:
            cipher = suggested_cipher
        else:
            cipher = self._generate_cipher(entity_type)

        self.text_to_cipher[entity_text] = cipher
        self.cipher_to_texts.setdefault(cipher, []).append(entity_text)
        return cipher

    def get_cipher_to_texts(self) -> dict[str, list[str]]:
        """Return the current cipher→texts mapping."""
        return {cipher: list(texts) for cipher, texts in self.cipher_to_texts.items()}


def anonymise_document(
    runtime: LLMRuntime,
    chunks: list[dict],
    config: dict | None = None,
    limiter=None,
) -> dict:
    """Anonymise all chunks of a document."""
    cfg = config or {}
    chunk_type_filter = _resolve_chunk_type_filter(cfg)
    include_regex = cfg.get("include_regex", True)
    fuzzy_threshold = int(cfg.get("fuzzy_threshold", DEFAULT_FUZZY_THRESHOLD))
    max_chunk_chars = int(cfg.get("max_chunk_chars", 16000))
    overlap_chars = int(cfg.get("overlap_chars", 500))
    mode = str(cfg.get("mode") or "document_ciphers")

    if mode == "parallel_generic":
        parallel_workers = int(cfg.get("parallel_workers", DEFAULT_PARALLEL_WORKERS))
        return _anonymise_document_parallel(
            runtime=runtime,
            chunks=chunks,
            chunk_type_filter=chunk_type_filter,
            include_regex=include_regex,
            fuzzy_threshold=fuzzy_threshold,
            max_chunk_chars=max_chunk_chars,
            overlap_chars=overlap_chars,
            parallel_workers=parallel_workers,
            limiter=limiter,
        )

    return _anonymise_document_sequential(
        runtime=runtime,
        chunks=chunks,
        chunk_type_filter=chunk_type_filter,
        include_regex=include_regex,
        fuzzy_threshold=fuzzy_threshold,
        max_chunk_chars=max_chunk_chars,
        overlap_chars=overlap_chars,
        limiter=limiter,
    )


def _resolve_chunk_type_filter(config: dict[str, Any]) -> set[str] | None:
    raw_chunk_types = config.get("chunk_types")
    if isinstance(raw_chunk_types, list) and raw_chunk_types:
        return set(str(chunk_type) for chunk_type in raw_chunk_types)
    return None


def _should_process_chunk(chunk: dict[str, Any], chunk_type_filter: set[str] | None) -> bool:
    chunk_type = chunk.get("chunk_type", "")
    if chunk_type_filter and chunk_type not in chunk_type_filter:
        return False
    content = str(chunk.get("content", ""))
    return bool(content.strip())


def _empty_stats() -> dict[str, Any]:
    return {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "regex_entities": 0,
        "llm_entities": 0,
        "entity_counts": Counter(),
    }


def _build_output(
    *,
    anonymised_chunks: list[dict],
    cipher_map: dict[str, list[str]],
    entity_summary: Counter,
    total_regex_entities: int,
    total_llm_entities: int,
    total_prompt_tokens: int,
    total_completion_tokens: int,
    total_chunk_count: int,
    processed_chunk_count: int,
    overlap_chars: int,
    model_name: str,
) -> dict:
    return {
        "anonymised_chunks": anonymised_chunks,
        "cipher_map": cipher_map,
        "entity_summary": dict(entity_summary),
        "total_entities_anonymised": total_regex_entities + total_llm_entities,
        "regex_entities_removed": total_regex_entities,
        "llm_entities_extracted": total_llm_entities,
        "processing_version": PROCESSING_VERSION,
        "model": model_name,
        "total_prompt_tokens": total_prompt_tokens,
        "total_completion_tokens": total_completion_tokens,
        "total_chunk_count": total_chunk_count,
        "processed_chunk_count": processed_chunk_count,
        "overlap_chars": overlap_chars,
    }


def _anonymise_document_sequential(
    *,
    runtime: LLMRuntime,
    chunks: list[dict],
    chunk_type_filter: set[str] | None,
    include_regex: bool,
    fuzzy_threshold: int,
    max_chunk_chars: int,
    overlap_chars: int,
    limiter=None,
) -> dict:
    cipher_mapper = CipherMapper()
    entity_summary: Counter = Counter()
    total_prompt_tokens = 0
    total_completion_tokens = 0
    total_regex_entities = 0
    total_llm_entities = 0
    processed_chunk_count = 0

    anonymised_chunks: list[dict] = []

    for index, chunk in enumerate(chunks):
        if not _should_process_chunk(chunk, chunk_type_filter):
            anonymised_chunks.append(chunk)
            continue

        anonymised_content, chunk_stats = _process_chunk(
            runtime=runtime,
            chunks=chunks,
            chunk_index=index,
            cipher_mapper=cipher_mapper,
            include_regex=include_regex,
            fuzzy_threshold=fuzzy_threshold,
            max_chunk_chars=max_chunk_chars,
            overlap_chars=overlap_chars,
            limiter=limiter,
        )
        anonymised_chunks.append({**chunk, "content": anonymised_content})
        for entity_type, count in chunk_stats["entity_counts"].items():
            entity_summary[entity_type] += count
        total_prompt_tokens += chunk_stats["prompt_tokens"]
        total_completion_tokens += chunk_stats["completion_tokens"]
        total_regex_entities += chunk_stats["regex_entities"]
        total_llm_entities += chunk_stats["llm_entities"]
        processed_chunk_count += 1

    anonymised_chunks = _final_entity_sweep(anonymised_chunks, cipher_mapper, fuzzy_threshold)

    return _build_output(
        anonymised_chunks=anonymised_chunks,
        cipher_map=cipher_mapper.get_cipher_to_texts(),
        entity_summary=entity_summary,
        total_regex_entities=total_regex_entities,
        total_llm_entities=total_llm_entities,
        total_prompt_tokens=total_prompt_tokens,
        total_completion_tokens=total_completion_tokens,
        total_chunk_count=len(chunks),
        processed_chunk_count=processed_chunk_count,
        overlap_chars=overlap_chars,
        model_name=runtime.model_name,
    )


def _anonymise_document_parallel(
    *,
    runtime: LLMRuntime,
    chunks: list[dict],
    chunk_type_filter: set[str] | None,
    include_regex: bool,
    fuzzy_threshold: int,
    max_chunk_chars: int,
    overlap_chars: int,
    parallel_workers: int,
    limiter=None,
) -> dict:
    anonymised_chunks: list[dict] = [chunk for chunk in chunks]
    entity_summary: Counter = Counter()
    total_prompt_tokens = 0
    total_completion_tokens = 0
    total_regex_entities = 0
    total_llm_entities = 0
    processed_chunk_count = 0
    merged_cipher_map: dict[str, list[str]] = {}

    eligible_indexes = [index for index, chunk in enumerate(chunks) if _should_process_chunk(chunk, chunk_type_filter)]
    if not eligible_indexes:
        return _build_output(
            anonymised_chunks=anonymised_chunks,
            cipher_map=merged_cipher_map,
            entity_summary=entity_summary,
            total_regex_entities=0,
            total_llm_entities=0,
            total_prompt_tokens=0,
            total_completion_tokens=0,
            total_chunk_count=len(chunks),
            processed_chunk_count=0,
            overlap_chars=overlap_chars,
            model_name=runtime.model_name,
        )

    worker_count = max(1, min(parallel_workers, len(eligible_indexes)))

    def process_one(index: int) -> tuple[int, dict, dict, dict[str, list[str]]]:
        chunk_cipher_mapper = CipherMapper(generic_labels=True)
        anonymised_content, chunk_stats = _process_chunk(
            runtime=runtime,
            chunks=chunks,
            chunk_index=index,
            cipher_mapper=chunk_cipher_mapper,
            include_regex=include_regex,
            fuzzy_threshold=fuzzy_threshold,
            max_chunk_chars=max_chunk_chars,
            overlap_chars=overlap_chars,
            limiter=limiter,
        )
        return index, {**chunks[index], "content": anonymised_content}, chunk_stats, chunk_cipher_mapper.get_cipher_to_texts()

    with concurrent.futures.ThreadPoolExecutor(max_workers=worker_count) as pool:
        futures = {pool.submit(process_one, index): index for index in eligible_indexes}
        for future in concurrent.futures.as_completed(futures):
            index, anonymised_chunk, chunk_stats, chunk_cipher_map = future.result()
            anonymised_chunks[index] = anonymised_chunk
            _merge_cipher_maps(merged_cipher_map, chunk_cipher_map)
            total_prompt_tokens += chunk_stats["prompt_tokens"]
            total_completion_tokens += chunk_stats["completion_tokens"]
            total_regex_entities += chunk_stats["regex_entities"]
            total_llm_entities += chunk_stats["llm_entities"]
            for entity_type, count in chunk_stats["entity_counts"].items():
                entity_summary[entity_type] += count
            processed_chunk_count += 1

    return _build_output(
        anonymised_chunks=anonymised_chunks,
        cipher_map=merged_cipher_map,
        entity_summary=entity_summary,
        total_regex_entities=total_regex_entities,
        total_llm_entities=total_llm_entities,
        total_prompt_tokens=total_prompt_tokens,
        total_completion_tokens=total_completion_tokens,
        total_chunk_count=len(chunks),
        processed_chunk_count=processed_chunk_count,
        overlap_chars=overlap_chars,
        model_name=runtime.model_name,
    )


def _merge_cipher_maps(target: dict[str, list[str]], source: dict[str, list[str]]) -> None:
    for cipher, texts in source.items():
        bucket = target.setdefault(cipher, [])
        seen = set(bucket)
        for text in texts:
            if text not in seen:
                bucket.append(text)
                seen.add(text)
def _process_chunk(
    *,
    runtime: LLMRuntime,
    chunks: list[dict],
    chunk_index: int,
    cipher_mapper: CipherMapper,
    include_regex: bool,
    fuzzy_threshold: int,
    max_chunk_chars: int,
    overlap_chars: int,
    limiter=None,
) -> tuple[str, dict]:
    """Process a single chunk through regex + LLM pipeline."""
    original_content = str(chunks[chunk_index].get("content", ""))
    working_content = original_content
    stats = _empty_stats()

    if include_regex:
        regex_matches = find_regex_pii(working_content)
        if regex_matches:
            working_content, regex_count = apply_regex_redactions(working_content, regex_matches)
            stats["regex_entities"] = regex_count
            logger.debug("Regex pass removed %d entities from chunk %d", regex_count, chunk_index)

    prefix_ctx, _main_text, suffix_ctx = build_context_window(chunks, chunk_index, overlap_chars=overlap_chars)
    llm_input = format_context_for_llm(prefix_ctx, working_content, suffix_ctx)
    sub_chunks = sub_chunk_text(llm_input, max_chars=max_chunk_chars)

    all_validated_mappings: list[dict] = []
    for sub_chunk in sub_chunks:
        validated, prompt_tokens, completion_tokens = extract_entities(
            runtime=runtime,
            chunk_text_with_context=sub_chunk,
            cipher_to_texts=cipher_mapper.get_cipher_to_texts(),
            limiter=limiter,
        )
        stats["prompt_tokens"] += prompt_tokens
        stats["completion_tokens"] += completion_tokens
        all_validated_mappings.extend(validated)

    for mapping in all_validated_mappings:
        entity_text = str(mapping["text"]).strip()
        entity_type = mapping["type"]
        suggested_cipher = mapping.get("cipher")

        if not entity_text:
            continue

        if not suggested_cipher or suggested_cipher not in cipher_mapper.cipher_to_texts:
            inferred = _find_variant_cipher(entity_text, entity_type, cipher_mapper)
            if inferred:
                suggested_cipher = inferred

        cipher_mapper.get_or_assign(entity_text, entity_type, suggested_cipher)
        stats["entity_counts"][entity_type] += 1
        stats["llm_entities"] += 1

    all_replacements: list[tuple[int, int, str, str]] = []
    for entity_text, cipher in cipher_mapper.text_to_cipher.items():
        is_acronym = len(entity_text) <= 3 and entity_text.isupper()
        matches = find_all_matches(
            original_content,
            entity_text,
            is_acronym=is_acronym,
            fuzzy_threshold=fuzzy_threshold,
        )
        for start, end, matched_text in matches:
            all_replacements.append((start, end, matched_text, cipher))

    for cipher, texts in cipher_mapper.cipher_to_texts.items():
        if not cipher.startswith("COMPANY"):
            continue
        for entity_text in list(texts):
            variants = derive_company_variants(entity_text)
            for variant in variants:
                if variant in cipher_mapper.text_to_cipher:
                    continue
                variant_matches = find_all_matches(
                    original_content,
                    variant,
                    is_acronym=False,
                    fuzzy_threshold=100,
                )
                if variant_matches:
                    cipher_mapper.get_or_assign(variant, "COMPANY", cipher)
                    for start, end, matched_text in variant_matches:
                        all_replacements.append((start, end, matched_text, cipher))

    resolved = resolve_overlaps(all_replacements)
    anonymised_content = apply_replacements(original_content, resolved)
    return anonymised_content, stats


def _find_variant_cipher(
    entity_text: str,
    entity_type: str,
    cipher_mapper: CipherMapper,
) -> str | None:
    """Check if entity_text is a variant of an existing entity."""
    text_lower = entity_text.lower().strip()

    for cipher, texts in cipher_mapper.cipher_to_texts.items():
        if not cipher.startswith(entity_type):
            continue

        for known_text in texts:
            known_lower = known_text.lower().strip()
            if text_lower in known_lower or known_lower in text_lower:
                return cipher

        if entity_type == "COMPANY":
            for known_text in texts:
                variants = derive_company_variants(known_text)
                if text_lower in [variant.lower() for variant in variants]:
                    return cipher

    return None


def _final_entity_sweep(
    anonymised_chunks: list[dict],
    cipher_mapper: CipherMapper,
    fuzzy_threshold: int,
) -> list[dict]:
    """Re-scan all chunks for entities discovered in later chunks."""
    if not cipher_mapper.text_to_cipher:
        return anonymised_chunks

    result = []
    for chunk in anonymised_chunks:
        content = str(chunk.get("content", ""))
        if not content.strip():
            result.append(chunk)
            continue

        all_replacements: list[tuple[int, int, str, str]] = []
        for entity_text, cipher in cipher_mapper.text_to_cipher.items():
            if entity_text.upper() == entity_text and "_" in entity_text:
                continue
            is_acronym = len(entity_text) <= 3 and entity_text.isupper()
            matches = find_all_matches(
                content,
                entity_text,
                is_acronym=is_acronym,
                fuzzy_threshold=fuzzy_threshold,
            )
            for start, end, matched_text in matches:
                all_replacements.append((start, end, matched_text, cipher))

        if all_replacements:
            resolved = resolve_overlaps(all_replacements)
            content = apply_replacements(content, resolved)
            logger.debug("Final sweep: applied %d replacements to chunk", len(resolved))

        result.append({**chunk, "content": content})

    return result
