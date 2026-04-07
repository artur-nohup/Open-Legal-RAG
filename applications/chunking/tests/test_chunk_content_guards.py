from __future__ import annotations

from agentic_chunker.core.executor import Chunk, ChunkingExecutor
from agentic_chunker.core.models import ChunkingTemplate
from agentic_chunker.core.validation import Validator
from chunking_worker.chunker import _materialize_chunks
from chunking_worker.sql_client import _filter_persistable_chunks


def test_executor_filters_non_substantive_line_ranges_by_default():
    text = "Alpha\n---\nBeta"
    template = ChunkingTemplate.model_validate(
        {
            "chunks": [
                {"method": "line_range", "start": 1, "end": 1},
                {"method": "line_range", "start": 2, "end": 2},
                {"method": "line_range", "start": 3, "end": 3},
            ]
        }
    )

    chunks = ChunkingExecutor(template).execute(text)

    assert [chunk.content for chunk in chunks] == ["Alpha", "Beta"]


def test_validator_still_reports_non_substantive_chunks_for_retry_feedback():
    text = "Alpha\n---\nBeta"
    template = ChunkingTemplate.model_validate(
        {
            "chunks": [
                {"method": "line_range", "start": 1, "end": 1},
                {"method": "line_range", "start": 2, "end": 2},
                {"method": "line_range", "start": 3, "end": 3},
            ]
        }
    )

    result = Validator().validate(template, text)

    assert any(
        error.rule_name == "no_empty_chunks" and "non-substantive" in error.message
        for error in result.errors
    )


def test_materialize_and_persistence_filters_drop_non_substantive_chunks_and_reindex():
    raw_chunks = [
        Chunk(
            content="Alpha",
            start_line=1,
            end_line=1,
            depth=0,
            hierarchy_path="0",
            rule_type="line_range",
            pattern_used="lines 1-1",
        ),
        Chunk(
            content="---",
            start_line=2,
            end_line=2,
            depth=0,
            hierarchy_path="1",
            rule_type="line_range",
            pattern_used="lines 2-2",
        ),
        Chunk(
            content="Beta",
            start_line=3,
            end_line=3,
            depth=0,
            hierarchy_path="2",
            rule_type="line_range",
            pattern_used="lines 3-3",
        ),
    ]

    materialized = _materialize_chunks(raw_chunks)
    persisted = _filter_persistable_chunks(
        materialized
        + [
            {
                "chunk_index": 99,
                "content": "!!!",
                "start_line": 4,
                "end_line": 4,
                "depth": 0,
                "hierarchy_path": "3",
                "rule_type": "line_range",
                "pattern_used": "lines 4-4",
            }
        ]
    )

    assert [chunk["content"] for chunk in materialized] == ["Alpha", "Beta"]
    assert [chunk["chunk_index"] for chunk in materialized] == [0, 1]
    assert [chunk["content"] for chunk in persisted] == ["Alpha", "Beta"]
    assert [chunk["chunk_index"] for chunk in persisted] == [0, 1]


def test_materialize_chunks_flattens_leaf_children_under_headed_parents():
    raw_chunks = [
        Chunk(
            content="Section Heading\nChild body line",
            start_line=1,
            end_line=2,
            depth=0,
            hierarchy_path="0",
            rule_type="regex_split",
            pattern_used="^Section",
            chunk_type="REST",
            heading_line_count=1,
            children=[
                Chunk(
                    content="Child body line",
                    start_line=2,
                    end_line=2,
                    depth=1,
                    hierarchy_path="0.0",
                    rule_type="line_range",
                    pattern_used="lines 2-2",
                    breadcrumb=["Section Heading"],
                )
            ],
        )
    ]

    materialized = _materialize_chunks(raw_chunks)

    assert len(materialized) == 1
    assert materialized[0]["content"] == "Child body line"
    assert materialized[0]["hierarchy_path"] == "0.0"
    assert materialized[0]["chunk_type"] == "REST"
    assert materialized[0]["breadcrumb"] == ["Section Heading"]
    assert materialized[0]["heading_line_count"] == 0
    assert materialized[0]["chunk_index"] == 0


def test_validator_rejects_heading_lines_when_clause_body_starts_on_same_line():
    text = "\n".join(
        [
            "1. The Receiving Party shall protect Confidential Information",
            "with reasonable care.",
        ]
    )
    template = ChunkingTemplate.model_validate(
        {
            "chunks": [
                {
                    "method": "line_range",
                    "start": 1,
                    "end": 2,
                    "heading_lines": 1,
                    "chunk_type": "REST",
                }
            ]
        }
    )

    result = Validator().validate(template, text)

    assert any(
        error.rule_name == "heading_lines_standalone"
        and "Only use heading_lines when the heading is on its own line" in error.message
        for error in result.errors
    )


def test_validator_auto_infers_heading_lines_for_manual_parent_heading():
    text = "\n".join(
        [
            "Section Heading",
            "First clause body.",
            "Second clause body.",
        ]
    )
    template = ChunkingTemplate.model_validate(
        {
            "chunks": [
                {
                    "method": "line_range",
                    "start": 1,
                    "end": 3,
                    "chunk_type": "REST",
                    "children": [
                        {"method": "line_range", "start": 2, "end": 2},
                        {"method": "line_range", "start": 3, "end": 3},
                    ],
                }
            ]
        }
    )

    result = Validator().validate(template, text)
    chunks = ChunkingExecutor(template).execute(text)
    materialized = _materialize_chunks(chunks)

    assert result.passed
    assert template.chunks[0].heading_lines == 1
    assert [chunk["breadcrumb"] for chunk in materialized] == [
        ["Section Heading"],
        ["Section Heading"],
    ]


def test_validator_auto_infers_nested_heading_lines_for_manual_clause_groups():
    text = "\n".join(
        [
            "Warranties of the Sellers",
            "General Provisions on Sellers' Warranties",
            "0.0.30 First warranty clause.",
            "0.0.31 Second warranty clause.",
        ]
    )
    template = ChunkingTemplate.model_validate(
        {
            "chunks": [
                {
                    "method": "line_range",
                    "start": 1,
                    "end": 4,
                    "chunk_type": "REST",
                    "children": [
                        {
                            "method": "line_range",
                            "start": 2,
                            "end": 4,
                            "children": [
                                {"method": "line_range", "start": 3, "end": 3},
                                {"method": "line_range", "start": 4, "end": 4},
                            ],
                        }
                    ],
                }
            ]
        }
    )

    result = Validator().validate(template, text)
    chunks = ChunkingExecutor(template).execute(text)
    materialized = _materialize_chunks(chunks)

    assert result.passed
    assert template.chunks[0].heading_lines == 1
    assert template.chunks[0].children[0].heading_lines == 1
    assert [chunk["breadcrumb"] for chunk in materialized] == [
        [
            "Warranties of the Sellers",
            "General Provisions on Sellers' Warranties",
        ],
        [
            "Warranties of the Sellers",
            "General Provisions on Sellers' Warranties",
        ],
    ]


def test_validator_allows_heading_lines_for_clean_standalone_heading():
    text = "\n".join(
        [
            "1. Return of Materials",
            "The Receiving Party shall return all materials upon request.",
        ]
    )
    template = ChunkingTemplate.model_validate(
        {
            "chunks": [
                {
                    "method": "line_range",
                    "start": 1,
                    "end": 2,
                    "heading_lines": 1,
                    "chunk_type": "REST",
                }
            ]
        }
    )

    result = Validator().validate(template, text)

    assert not any(
        error.rule_name == "heading_lines_standalone" for error in result.errors
    )
