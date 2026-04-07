from unittest.mock import MagicMock

import indexing_worker.indexer as indexer
import pytest


def _config(**overrides):
    config = {
        "index_name": "spa-warranty-clauses",
        "embedding_dims": 1536,
        "metadata_fields": [],
        "include_field_extraction": False,
        "breadcrumb_separator": " > ",
        "chunk_types": ["WARRANTY"],
    }
    config.update(overrides)
    return config


def test_ensure_index_mapping_uses_runtime_embedding_dims_for_new_index():
    client = MagicMock()
    client.indices.exists.return_value = False

    indexer.ensure_index_mapping(client, "spa-warranty-clauses", _config())

    kwargs = client.indices.create.call_args.kwargs
    assert kwargs["mappings"]["properties"]["content_en"]["analyzer"] == "english"
    assert kwargs["mappings"]["properties"]["content_de"]["analyzer"] == "german"
    assert kwargs["mappings"]["properties"]["document_language"]["type"] == "keyword"
    assert kwargs["mappings"]["properties"]["content_vector"]["dims"] == 1536
    client.indices.put_mapping.assert_not_called()


def test_ensure_index_mapping_rejects_existing_index_with_wrong_dims():
    client = MagicMock()
    client.indices.exists.return_value = True
    client.indices.get_mapping.return_value = {
        "spa-warranty-clauses": {
            "mappings": {
                "properties": {
                    "content_vector": {
                        "type": "dense_vector",
                        "dims": 1024,
                    }
                }
            }
        }
    }

    with pytest.raises(ValueError, match="dims=1024"):
        indexer.ensure_index_mapping(client, "spa-warranty-clauses", _config())

    client.indices.put_mapping.assert_not_called()


def test_ensure_index_mapping_tolerates_concurrent_index_creation(monkeypatch):
    class ConcurrentCreateError(Exception):
        def __init__(self):
            self.error = "resource_already_exists_exception"
            self.info = {"error": {"type": "resource_already_exists_exception"}}

    monkeypatch.setattr(indexer.elasticsearch, "BadRequestError", ConcurrentCreateError)

    client = MagicMock()
    client.indices.exists.return_value = False
    client.indices.create.side_effect = ConcurrentCreateError()
    client.indices.get_mapping.return_value = {
        "spa-warranty-clauses": {
            "mappings": {
                "properties": {
                    "content_vector": {
                        "type": "dense_vector",
                        "dims": 1536,
                    }
                }
            }
        }
    }

    indexer.ensure_index_mapping(client, "spa-warranty-clauses", _config())

    client.indices.create.assert_called_once()
    client.indices.get_mapping.assert_called_once_with(index="spa-warranty-clauses")
    client.indices.put_mapping.assert_called_once()


def test_ensure_index_mapping_rejects_wrong_dims_after_concurrent_create(monkeypatch):
    class ConcurrentCreateError(Exception):
        def __init__(self):
            self.error = "resource_already_exists_exception"
            self.info = {"error": {"type": "resource_already_exists_exception"}}

    monkeypatch.setattr(indexer.elasticsearch, "BadRequestError", ConcurrentCreateError)

    client = MagicMock()
    client.indices.exists.return_value = False
    client.indices.create.side_effect = ConcurrentCreateError()
    client.indices.get_mapping.return_value = {
        "spa-warranty-clauses": {
            "mappings": {
                "properties": {
                    "content_vector": {
                        "type": "dense_vector",
                        "dims": 1024,
                    }
                }
            }
        }
    }

    with pytest.raises(ValueError, match="dims=1024"):
        indexer.ensure_index_mapping(client, "spa-warranty-clauses", _config())

    client.indices.put_mapping.assert_not_called()


def test_bulk_index_returns_persistable_error_details(monkeypatch):
    def fake_bulk(client, documents, raise_on_error=False):
        return 0, [{
            "index": {
                "_index": "spa-warranty-clauses",
                "_id": "10009962200_v1_1",
                "status": 400,
                "error": {
                    "type": "document_parsing_exception",
                    "reason": "dense_vector dims mismatch",
                },
            }
        }]

    monkeypatch.setattr(indexer, "bulk", fake_bulk)

    stats = indexer.bulk_index(MagicMock(), [{"_id": "10009962200_v1_1"}])

    assert stats["indexed"] == 0
    assert stats["errors"] == 1
    assert "document_parsing_exception" in stats["error_details"]
    assert "10009962200_v1_1" in stats["error_details"]


def test_build_es_documents_reconstructs_breadcrumb_when_precomputed_value_is_empty():
    chunks_data = {
        "chunks": [
            {
                "chunk_index": 0,
                "content": "Tax Matters\nSome section body",
                "chunk_type": "SECTION",
                "hierarchy_path": "1",
                "breadcrumb": "[]",
                "heading_line_count": 0,
            },
            {
                "chunk_index": 1,
                "content": "(i) As of the Signing Date...",
                "chunk_type": "WARRANTY",
                "hierarchy_path": "1.0",
                "breadcrumb": "[]",
                "heading_line_count": 0,
            },
        ]
    }
    embedding_data = {"embeddings": {"1": [0.1, 0.2, 0.3]}}

    docs = indexer.build_es_documents(
        row_key="doc-1",
        chunks_data=chunks_data,
        embedding_data=embedding_data,
        metadata={},
        field_extraction=None,
        config=_config(),
    )

    assert len(docs) == 1
    assert docs[0]["breadcrumb"] == ["Tax Matters"]
    assert docs[0]["content_with_context"] == "Tax Matters > (i) As of the Signing Date..."


def test_build_es_documents_routes_monolingual_content_to_language_specific_fields(monkeypatch):
    monkeypatch.setattr(indexer, "detect_document_language", lambda chunks, field_extraction=None: "GERMAN")

    chunks_data = {
        "chunks": [
            {
                "chunk_index": 0,
                "content": "Die Gewährleistung gilt für zwölf Monate.",
                "chunk_type": "WARRANTY",
                "hierarchy_path": "1",
                "breadcrumb": "[]",
                "heading_line_count": 0,
            }
        ]
    }
    embedding_data = {"embeddings": {"0": [0.1, 0.2, 0.3]}}

    docs = indexer.build_es_documents(
        row_key="doc-2",
        chunks_data=chunks_data,
        embedding_data=embedding_data,
        metadata={},
        field_extraction=None,
        config=_config(),
    )

    assert len(docs) == 1
    assert docs[0]["document_language"] == "GERMAN"
    assert docs[0]["content_de"] == "Die Gewährleistung gilt für zwölf Monate."
    assert docs[0]["content_with_context_de"] == "Die Gewährleistung gilt für zwölf Monate."
    assert "content_en" not in docs[0]


def test_build_es_documents_skips_excluded_chunk_indices():
    chunks_data = {
        "chunks": [
            {
                "chunk_index": 0,
                "content": "Keep me",
                "chunk_type": "WARRANTY",
                "hierarchy_path": "1",
                "breadcrumb": "[]",
                "heading_line_count": 0,
            },
            {
                "chunk_index": 1,
                "content": "Drop me",
                "chunk_type": "WARRANTY",
                "hierarchy_path": "2",
                "breadcrumb": "[]",
                "heading_line_count": 0,
            },
        ]
    }
    embedding_data = {"embeddings": {"0": [0.1, 0.2, 0.3], "1": [0.4, 0.5, 0.6]}}

    docs = indexer.build_es_documents(
        row_key="doc-3",
        chunks_data=chunks_data,
        embedding_data=embedding_data,
        metadata={},
        field_extraction=None,
        config=_config(),
        excluded_chunk_indices={1},
    )

    assert len(docs) == 1
    assert docs[0]["chunk_index"] == 0


def test_build_es_documents_skips_non_substantive_chunks():
    chunks_data = {
        "chunks": [
            {
                "chunk_index": 0,
                "content": "---",
                "chunk_type": "WARRANTY",
                "hierarchy_path": "1",
                "breadcrumb": "[]",
                "heading_line_count": 0,
            },
            {
                "chunk_index": 1,
                "content": "Meaningful clause text",
                "chunk_type": "WARRANTY",
                "hierarchy_path": "2",
                "breadcrumb": "[]",
                "heading_line_count": 0,
            },
        ]
    }
    embedding_data = {"embeddings": {"0": [0.1, 0.2, 0.3], "1": [0.4, 0.5, 0.6]}}

    docs = indexer.build_es_documents(
        row_key="doc-4",
        chunks_data=chunks_data,
        embedding_data=embedding_data,
        metadata={},
        field_extraction=None,
        config=_config(),
    )

    assert len(docs) == 1
    assert docs[0]["chunk_index"] == 1


def test_delete_documents_uses_chunk_filter_when_chunk_indices_are_supplied():
    client = MagicMock()
    client.delete_by_query.return_value = {"deleted": 1, "failures": []}

    stats = indexer.delete_documents(client, "spa-warranty-clauses", "doc-4", [7, 9])

    assert stats["deleted"] == 1
    kwargs = client.delete_by_query.call_args.kwargs
    assert kwargs["index"] == "spa-warranty-clauses"
    assert kwargs["query"]["bool"]["filter"][0] == {"term": {"row_key": "doc-4"}}
    assert kwargs["query"]["bool"]["filter"][1] == {"terms": {"chunk_index": [7, 9]}}


def test_detect_document_language_prefers_field_extraction_override():
    language = indexer.detect_document_language(
        chunks=[{"content": "This chunk text should not matter."}],
        field_extraction={"fields": {"document_language": "english_german_mixed"}},
    )

    assert language == "ENGLISH_GERMAN_MIXED"


def test_detect_document_language_marks_mixed_when_samples_disagree(monkeypatch):
    class FakeIdentifier:
        def __init__(self):
            self.calls = 0

        def classify(self, text):
            self.calls += 1
            if self.calls == 1:
                return "en", 0.98
            if self.calls == 2:
                return "de", 0.99
            return "de", 0.99

    monkeypatch.setattr(indexer, "_get_language_identifier", lambda: FakeIdentifier())
    monkeypatch.setattr(indexer, "_extract_detection_segments", lambda chunks: [])

    language = indexer.detect_document_language(
        chunks=[{"content": ("A" * 1200) + (" B" * 1200) + (" C" * 1200)}],
    )

    assert language == "ENGLISH_GERMAN_MIXED"


def test_detect_document_language_marks_short_parallel_text_as_mixed():
    language = indexer.detect_document_language(
        chunks=[{
            "content": (
                "The Seller shall deliver the goods within ten business days. "
                "Der Käufer ist verpflichtet, den Kaufpreis innerhalb von vierzehn Tagen "
                "nach Rechnungsstellung zu zahlen."
            )
        }],
    )

    assert language == "ENGLISH_GERMAN_MIXED"


def test_detect_document_language_keeps_mostly_german_text_german():
    language = indexer.detect_document_language(
        chunks=[{
            "content": (
                "Der Verkäufer gewährleistet die Mangelfreiheit der gelieferten Waren für zwölf Monate. "
                "Der Käufer hat Mängel unverzüglich schriftlich anzuzeigen. "
                "The Seller. "
            )
        }],
    )

    assert language == "GERMAN"
