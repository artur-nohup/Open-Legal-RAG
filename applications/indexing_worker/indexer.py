"""Core Elasticsearch indexing logic for the indexing pipeline."""

import json
import logging
import os
import re
import threading
from typing import Any

import elasticsearch
from elasticsearch import Elasticsearch
from elasticsearch.helpers import bulk
from py3langid.langid import LanguageIdentifier, MODEL_FILE
from tenacity import retry, retry_if_exception_type, stop_after_delay, wait_random_exponential, before_sleep_log

logger = logging.getLogger(__name__)

_BULK_ERROR_PREVIEW_LIMIT = 5
_TEXT_COLLAPSE_RE = re.compile(r"\s+")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?;:])\s+")
_MIN_SAMPLE_ALPHA_CHARS = 80
_MIN_SEGMENT_ALPHA_CHARS = 40
_SAMPLE_CHAR_BUDGET = 900
_FALLBACK_CHAR_BUDGET = 5000
_MAX_SEGMENT_SAMPLES = 24
_SUPPORTED_LANGUAGE_CODES = {"en", "de"}
_LANGUAGE_BY_CODE = {
    "en": "ENGLISH",
    "de": "GERMAN",
}
_LANGUAGE_ALIASES = {
    "EN": "ENGLISH",
    "DE": "GERMAN",
    "ENGLISH": "ENGLISH",
    "GERMAN": "GERMAN",
    "DEUTSCH": "GERMAN",
    "ENGLISH_GERMAN_MIXED": "ENGLISH_GERMAN_MIXED",
    "GERMAN_ENGLISH_MIXED": "ENGLISH_GERMAN_MIXED",
    "MIXED": "ENGLISH_GERMAN_MIXED",
    "OTHER": "OTHER",
    "UNKNOWN": "OTHER",
}
_LANGUAGE_DETECTOR = threading.local()


def _has_substantive_content(text: str | None) -> bool:
    if not text:
        return False
    return any(char.isalnum() for char in text)


def create_es_client() -> Elasticsearch:
    """Create ES client from env vars (basic auth from EC Serverless credentials)."""
    url = os.environ["ELASTICSEARCH_URL"]
    username = os.environ["ELASTICSEARCH_USERNAME"]
    password = os.environ["ELASTICSEARCH_PASSWORD"]
    return Elasticsearch(url, basic_auth=(username, password))


def ensure_index_mapping(client: Elasticsearch, index_name: str, config: dict) -> None:
    """Create index if not exists, then update mapping for any new fields."""
    embedding_dims = config.get("embedding_dims")
    if not isinstance(embedding_dims, int) or embedding_dims <= 0:
        raise ValueError(f"Invalid embedding_dims for index '{index_name}': {embedding_dims!r}")

    # Core mapping (always present)
    core_properties = {
        "content": {"type": "text"},
        "content_en": {"type": "text", "analyzer": "english"},
        "content_de": {"type": "text", "analyzer": "german"},
        "content_with_context": {"type": "text"},
        "content_with_context_en": {"type": "text", "analyzer": "english"},
        "content_with_context_de": {"type": "text", "analyzer": "german"},
        "content_vector": {
            "type": "dense_vector",
            "dims": embedding_dims,
            "index": True,
            "similarity": "cosine",
        },
        "hierarchy_path": {"type": "keyword"},
        "chunk_type": {"type": "keyword"},
        "breadcrumb": {"type": "keyword"},
        "row_key": {"type": "keyword"},
        "chunk_index": {"type": "integer"},
        "heading_line_count": {"type": "integer"},
        "document_language": {"type": "keyword"},
    }

    # Add configured metadata fields
    for mf in config.get("metadata_fields", []):
        core_properties[mf["es_field"]] = {"type": mf["es_type"]}

    # Add field extraction fields as keyword
    if config.get("include_field_extraction"):
        for ff in config.get("field_extraction_fields", []):
            core_properties[ff] = {"type": "keyword"}

    if client.indices.exists(index=index_name):
        _sync_existing_index_mapping(client, index_name, core_properties, embedding_dims)
        return

    try:
        client.indices.create(
            index=index_name,
            mappings={"properties": core_properties},
        )
    except elasticsearch.BadRequestError as exc:
        if not _is_resource_already_exists_error(exc):
            raise

        logger.info("Index %s was created concurrently; validating mapping", index_name)
        _sync_existing_index_mapping(client, index_name, core_properties, embedding_dims)
        return

    logger.info("Created index %s", index_name)


def _sync_existing_index_mapping(
    client: Elasticsearch,
    index_name: str,
    core_properties: dict[str, dict[str, Any]],
    embedding_dims: int,
) -> None:
    existing_mapping = client.indices.get_mapping(index=index_name)
    existing_dims = _extract_content_vector_dims(existing_mapping, index_name)
    if existing_dims is not None and existing_dims != embedding_dims:
        raise ValueError(
            f"Index '{index_name}' content_vector dims={existing_dims}, "
            f"but current embeddings are dims={embedding_dims}. "
            "Use a new index name or recreate the index with the correct mapping."
        )

    client.indices.put_mapping(
        index=index_name,
        properties=core_properties,
    )


def _is_resource_already_exists_error(exc: Exception) -> bool:
    if getattr(exc, "error", None) == "resource_already_exists_exception":
        return True

    info = getattr(exc, "info", None)
    if not isinstance(info, dict):
        return False

    payload = info.get("error")
    if isinstance(payload, dict):
        if payload.get("type") == "resource_already_exists_exception":
            return True
        root_cause = payload.get("root_cause")
        if isinstance(root_cause, list):
            return any(
                isinstance(item, dict) and item.get("type") == "resource_already_exists_exception"
                for item in root_cause
            )

    return False


def _extract_content_vector_dims(mapping_response: dict[str, Any], index_name: str) -> int | None:
    """Extract content_vector dims from an Elasticsearch get_mapping response."""
    index_mapping = mapping_response.get(index_name, {})
    properties = index_mapping.get("mappings", {}).get("properties", {})
    content_vector = properties.get("content_vector", {})
    dims = content_vector.get("dims")
    return dims if isinstance(dims, int) and dims > 0 else None


def build_chunk_tree(chunks: list[dict]) -> dict[str, dict]:
    """Build dict from hierarchy_path to chunk for breadcrumb traversal."""
    return {c["hierarchy_path"]: c for c in chunks if c.get("hierarchy_path")}


def get_parent_path(hierarchy_path: str) -> str | None:
    """Get parent's hierarchy path. '1.0.0.2' -> '1.0.0', '1' -> None."""
    parts = hierarchy_path.rsplit(".", 1)
    return parts[0] if len(parts) > 1 else None


def _extract_heading_label(chunk: dict | None) -> str:
    """Extract a short breadcrumb label from a chunk's content."""
    if not chunk:
        return ""

    content = (chunk.get("content") or "").strip()
    if not content:
        return ""

    heading_line_count = chunk.get("heading_line_count") or 0
    lines = [line.strip() for line in content.splitlines()]

    if isinstance(heading_line_count, int) and heading_line_count > 0:
        heading_lines = [line for line in lines[:heading_line_count] if line]
        if heading_lines:
            return " ".join(heading_lines)[:200]

    first_line = next((line for line in lines if line), "")
    return first_line[:200]


def _parse_precomputed_breadcrumb(raw: Any) -> list[str]:
    """Parse persisted breadcrumb data, discarding empty labels."""
    if raw is None:
        return []

    parsed = raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return []

    if not isinstance(parsed, list):
        return []

    return [str(item).strip() for item in parsed if str(item).strip()]


def get_breadcrumb(chunk: dict, chunk_tree: dict[str, dict]) -> list[str]:
    """Walk up the hierarchy collecting meaningful ancestor labels."""
    labels: list[str] = []
    paths: list[str] = []
    path = get_parent_path(chunk.get("hierarchy_path", ""))

    while path is not None:
        paths.append(path)
        path = get_parent_path(path)

    for ancestor_path in reversed(paths):
        label = _extract_heading_label(chunk_tree.get(ancestor_path))
        if not label:
            # Backward-compat: older chunk data stored headings in ".h" nodes.
            label = _extract_heading_label(chunk_tree.get(f"{ancestor_path}.h"))
        if label and (not labels or labels[-1] != label):
            labels.append(label)

    return labels


def _get_language_identifier() -> LanguageIdentifier:
    """Return a thread-local language detector with normalized probabilities."""
    identifier = getattr(_LANGUAGE_DETECTOR, "identifier", None)
    if identifier is None:
        identifier = LanguageIdentifier.from_pickled_model(MODEL_FILE, norm_probs=True)
        _LANGUAGE_DETECTOR.identifier = identifier
    return identifier


def _normalize_language_label(raw: Any) -> str | None:
    if raw is None:
        return None
    label = str(raw).strip().upper()
    if not label:
        return None
    return _LANGUAGE_ALIASES.get(label)


def _language_from_field_extraction(field_extraction: dict | None) -> str | None:
    if not field_extraction:
        return None

    fields = field_extraction.get("fields")
    if not isinstance(fields, dict):
        return None

    for key in ("document_language", "language", "detected_language", "doc_language"):
        normalized = _normalize_language_label(fields.get(key))
        if normalized:
            return normalized
    return None


def _extract_detection_text(chunks: list[dict]) -> str:
    parts: list[str] = []
    for chunk in chunks:
        text = chunk.get("content")
        if not text:
            continue
        collapsed = _TEXT_COLLAPSE_RE.sub(" ", str(text)).strip()
        if collapsed:
            parts.append(collapsed)
    return "\n".join(parts)


def _alpha_char_count(text: str) -> int:
    return sum(1 for ch in text if ch.isalpha())


def _select_evenly(items: list[str], limit: int) -> list[str]:
    if len(items) <= limit:
        return items
    if limit <= 1:
        return [items[0]]

    step = (len(items) - 1) / (limit - 1)
    selected: list[str] = []
    for i in range(limit):
        item = items[round(i * step)]
        if not selected or selected[-1] != item:
            selected.append(item)
    return selected


def _extract_detection_segments(chunks: list[dict]) -> list[str]:
    segments: list[str] = []

    for chunk in chunks:
        text = chunk.get("content")
        if not text:
            continue

        normalized = _TEXT_COLLAPSE_RE.sub(" ", str(text)).strip()
        if not normalized:
            continue

        parts = [part.strip() for part in _SENTENCE_SPLIT_RE.split(normalized) if part.strip()]
        if len(parts) <= 1:
            if _alpha_char_count(normalized) >= _MIN_SEGMENT_ALPHA_CHARS:
                segments.append(normalized)
            continue

        for part in parts:
            if _alpha_char_count(part) >= _MIN_SEGMENT_ALPHA_CHARS:
                segments.append(part)

    return _select_evenly(segments, _MAX_SEGMENT_SAMPLES)


def _sample_detection_windows(text: str) -> list[str]:
    collapsed = _TEXT_COLLAPSE_RE.sub(" ", text).strip()
    if not collapsed:
        return []

    if len(collapsed) <= _SAMPLE_CHAR_BUDGET:
        return [collapsed]

    max_start = max(0, len(collapsed) - _SAMPLE_CHAR_BUDGET)
    starts = {
        0,
        max_start // 2,
        max_start,
    }

    windows: list[str] = []
    for start in sorted(starts):
        window = collapsed[start:start + _SAMPLE_CHAR_BUDGET].strip()
        if window:
            windows.append(window)
    return windows


def _has_enough_alpha(text: str) -> bool:
    return _alpha_char_count(text) >= _MIN_SAMPLE_ALPHA_CHARS


def _classify_segments(
    identifier: LanguageIdentifier,
    segments: list[str],
    min_prob: float,
) -> tuple[dict[str, int], dict[str, int], bool]:
    chars_by_language = {"ENGLISH": 0, "GERMAN": 0}
    segments_by_language = {"ENGLISH": 0, "GERMAN": 0}
    saw_other = False

    for segment in segments:
        alpha_chars = _alpha_char_count(segment)
        if alpha_chars < _MIN_SEGMENT_ALPHA_CHARS:
            continue

        lang, prob = identifier.classify(segment)
        if lang in _SUPPORTED_LANGUAGE_CODES and prob >= min_prob:
            label = _LANGUAGE_BY_CODE[lang]
            chars_by_language[label] += alpha_chars
            segments_by_language[label] += 1
        elif prob >= 0.9:
            saw_other = True

    return chars_by_language, segments_by_language, saw_other


def _decide_language_from_evidence(
    chars_by_language: dict[str, int],
    segments_by_language: dict[str, int],
    saw_other: bool,
) -> str | None:
    english_chars = chars_by_language["ENGLISH"]
    german_chars = chars_by_language["GERMAN"]
    total_supported_chars = english_chars + german_chars

    if english_chars >= 50 and german_chars >= 50:
        smaller_share = min(english_chars, german_chars) / total_supported_chars
        if smaller_share >= 0.15 or (
            segments_by_language["ENGLISH"] >= 2 and segments_by_language["GERMAN"] >= 2
        ):
            return "ENGLISH_GERMAN_MIXED"

    if german_chars >= 80 and english_chars < 50:
        return "GERMAN"
    if english_chars >= 80 and german_chars < 50:
        return "ENGLISH"

    if german_chars >= 120 and german_chars >= english_chars * 2:
        return "GERMAN"
    if english_chars >= 120 and english_chars >= german_chars * 2:
        return "ENGLISH"

    if saw_other and total_supported_chars == 0:
        return "OTHER"

    return None


def detect_document_language(chunks: list[dict], field_extraction: dict | None = None) -> str:
    """Classify the document as ENGLISH, GERMAN, ENGLISH_GERMAN_MIXED, or OTHER."""
    extracted = _language_from_field_extraction(field_extraction)
    if extracted:
        return extracted

    text = _extract_detection_text(chunks)
    if not text:
        return "OTHER"

    identifier = _get_language_identifier()
    segment_evidence = _classify_segments(identifier, _extract_detection_segments(chunks), min_prob=0.7)
    decision = _decide_language_from_evidence(*segment_evidence)
    if decision:
        return decision

    window_samples = [sample for sample in _sample_detection_windows(text) if _has_enough_alpha(sample)]
    window_evidence = _classify_segments(identifier, window_samples, min_prob=0.75)
    decision = _decide_language_from_evidence(*window_evidence)
    if decision:
        return decision

    fallback_lang, fallback_prob = identifier.classify(text[:_FALLBACK_CHAR_BUDGET])
    if fallback_lang in _SUPPORTED_LANGUAGE_CODES and fallback_prob >= 0.6:
        return _LANGUAGE_BY_CODE[fallback_lang]
    return "OTHER"


def _apply_language_fields(doc: dict, document_language: str, content: str, content_with_context: str) -> None:
    doc["document_language"] = document_language

    if document_language == "GERMAN":
        doc["content_de"] = content
        doc["content_with_context_de"] = content_with_context
    elif document_language == "ENGLISH":
        doc["content_en"] = content
        doc["content_with_context_en"] = content_with_context
    elif document_language == "ENGLISH_GERMAN_MIXED":
        doc["content_en"] = content
        doc["content_de"] = content
        doc["content_with_context_en"] = content_with_context
        doc["content_with_context_de"] = content_with_context


def build_es_documents(
    row_key: str,
    chunks_data: dict,
    embedding_data: dict,
    metadata: dict,
    field_extraction: dict | None,
    config: dict,
    excluded_chunk_indices: set[int] | None = None,
) -> list[dict]:
    """Build ES documents for leaf chunks matching configured chunk_types."""
    chunks = chunks_data.get("chunks", [])
    embeddings = embedding_data.get("embeddings", {})
    chunk_types_filter = set(config.get("chunk_types", ["CLAUSE", "BODY"]))
    excluded_chunk_indices = excluded_chunk_indices or set()
    separator = config.get("breadcrumb_separator", " | ")
    document_language = detect_document_language(chunks, field_extraction)

    chunk_tree = build_chunk_tree(chunks)
    documents = []

    for i, chunk in enumerate(chunks):
        chunk_type = chunk.get("chunk_type")
        if chunk_type not in chunk_types_filter:
            continue

        # Use explicit chunk_index if present, otherwise fall back to
        # positional index (matches how embedding_worker keys embeddings).
        chunk_index = chunk.get("chunk_index", i)
        if chunk_index in excluded_chunk_indices:
            continue

        # Get embedding vector
        vector = embeddings.get(str(chunk_index))
        if vector is None:
            continue

        # Pre-computed breadcrumb (new data) with fallback to .h lookup (old data)
        breadcrumb = _parse_precomputed_breadcrumb(chunk.get("breadcrumb"))
        if not breadcrumb:
            breadcrumb = get_breadcrumb(chunk, chunk_tree)

        hierarchy_path = chunk.get("hierarchy_path", "")
        content = chunk.get("content", "")
        if not _has_substantive_content(content):
            continue

        # Build content_with_context: breadcrumb trail + chunk content
        context_prefix = separator.join(breadcrumb)
        content_with_context = f"{context_prefix}{separator}{content}" if context_prefix else content

        doc = {
            "_index": config["index_name"],
            "_id": f"{row_key}_{chunk_index}",
            "content": content,
            "content_with_context": content_with_context,
            "content_vector": vector,
            "hierarchy_path": hierarchy_path,
            "chunk_type": chunk_type,
            "breadcrumb": breadcrumb,
            "row_key": row_key,
            "chunk_index": chunk_index,
            "heading_line_count": chunk.get("heading_line_count", 0),
        }
        _apply_language_fields(doc, document_language, content, content_with_context)

        # Add metadata fields
        for mf in config.get("metadata_fields", []):
            val = metadata.get(mf["source"])
            if val is not None:
                doc[mf["es_field"]] = val

        # Add field extraction fields
        if config.get("include_field_extraction") and field_extraction:
            fe_fields = field_extraction.get("fields", {})
            for ff in config.get("field_extraction_fields", []):
                val = fe_fields.get(ff)
                if val is not None:
                    doc[ff] = val

        documents.append(doc)

    return documents


@retry(
    wait=wait_random_exponential(multiplier=1, max=30),
    stop=stop_after_delay(120),
    retry=retry_if_exception_type((elasticsearch.ConnectionError, elasticsearch.ConnectionTimeout)),
    before_sleep=before_sleep_log(logger, logging.WARNING),
    reraise=True,
)
def bulk_index(client: Elasticsearch, documents: list[dict]) -> dict:
    """Bulk index documents to ES. Returns stats."""
    if not documents:
        return {"indexed": 0, "errors": 0, "error_details": None}

    success, errors = bulk(client, documents, raise_on_error=False)

    if errors:
        logger.warning("Bulk index had %d errors", len(errors))
        for err in errors[:5]:
            logger.warning("Bulk error: %s", err)

    error_list = errors if isinstance(errors, list) else []
    return {
        "indexed": success,
        "errors": len(error_list),
        "error_details": _summarize_bulk_errors(error_list),
    }


def delete_documents(
    client: Elasticsearch,
    index_name: str,
    row_key: str,
    chunk_indices: list[int] | None = None,
) -> dict:
    """Delete indexed documents for a row_key, optionally scoped to chunk indices."""
    if chunk_indices:
        query = {
            "bool": {
                "filter": [
                    {"term": {"row_key": row_key}},
                    {"terms": {"chunk_index": chunk_indices}},
                ]
            }
        }
    else:
        query = {"term": {"row_key": row_key}}

    response = client.delete_by_query(
        index=index_name,
        query=query,
        refresh=True,
        conflicts="proceed",
    )

    failures = response.get("failures", [])
    return {
        "deleted": response.get("deleted", 0),
        "errors": len(failures),
        "error_details": json.dumps(failures[:_BULK_ERROR_PREVIEW_LIMIT], ensure_ascii=False) if failures else None,
    }


def _summarize_bulk_errors(errors: list[dict]) -> str | None:
    """Convert bulk indexing errors into a compact JSON string for persistence."""
    if not errors:
        return None

    summary = []
    for err in errors[:_BULK_ERROR_PREVIEW_LIMIT]:
        action, payload = next(iter(err.items()))
        error_info = payload.get("error", {})
        summary.append({
            "action": action,
            "id": payload.get("_id"),
            "status": payload.get("status"),
            "type": error_info.get("type"),
            "reason": error_info.get("reason"),
        })

    if len(errors) > _BULK_ERROR_PREVIEW_LIMIT:
        summary.append({"truncated_error_count": len(errors) - _BULK_ERROR_PREVIEW_LIMIT})

    return json.dumps(summary, ensure_ascii=False)
