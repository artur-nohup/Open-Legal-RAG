from __future__ import annotations

import asyncio

from agentic_chunker.core.executor import ChunkingExecutor
from agentic_chunker.core.executor import Chunk
from agentic_chunker.core.models import ChunkingTemplate
from agentic_chunker.core.rechunker import _chunk_to_rule_dict, _enumerate_leaf_chunks, rechunk_oversized
from agentic_chunker.core.validation import (
    MaximumLeafChunkSizeRule,
    MinimumChunkCountRule,
    TotalLineCoverageRule,
    ValidationContext,
)
from agentic_chunker.llm.client import GenerationResult


class FakeChunkingClient:
    def __init__(self, responses: dict[str, dict | None]):
        self._responses = dict(responses)
        self.calls: list[str] = []
        self.inflight = 0
        self.max_inflight = 0

    async def generate(
        self,
        text: str,
        learned_presets=None,
        max_retries: int = 2,
        chunking_config=None,
        validator_override=None,
        generation_mode: str = "initial",
        rechunk_context=None,
        **kwargs,
    ) -> GenerationResult:
        assert generation_mode == "rechunk"
        assert rechunk_context is not None
        key = rechunk_context.hierarchy_path
        self.calls.append(key)
        self.inflight += 1
        self.max_inflight = max(self.max_inflight, self.inflight)
        await asyncio.sleep(0.01)
        self.inflight -= 1

        template_dict = self._responses.get(key)
        if template_dict is None:
            return GenerationResult(
                template=None,
                error=f"no template for {key}",
                tokens_used=0,
                input_tokens=0,
                output_tokens=0,
                latency_ms=0,
            )

        template = ChunkingTemplate.model_validate(template_dict)
        return GenerationResult(
            template=template,
            error=None,
            tokens_used=0,
            input_tokens=0,
            output_tokens=0,
            latency_ms=0,
        )


def test_maximum_leaf_chunk_size_rule_reports_oversized_leaf():
    rule = MaximumLeafChunkSizeRule(max_chars=10)
    chunk = Chunk(
        content="01234567890",
        start_line=1,
        end_line=1,
        depth=0,
        hierarchy_path="0",
        rule_type="line_range",
        pattern_used="lines 1-1",
        chunk_type="REST",
        children=[],
    )
    ctx = ValidationContext(
        template=ChunkingTemplate.model_validate({"chunks": [{"method": "line_range", "start": 1, "end": 1}]}),
        text=chunk.content,
        lines=[chunk.content],
        line_count=1,
        chunks=[chunk],
    )
    errors = rule.check(ctx)
    assert len(errors) == 1
    assert "exceeds the maximum of 10 chars" in errors[0].message


def test_parallel_rechunking_refines_independent_chunks():
    text = "alpha left\nalpha right\nbeta left\nbeta right"
    initial_template = ChunkingTemplate.model_validate(
        {
            "chunks": [
                {"method": "line_range", "start": 1, "end": 2, "chunk_type": "REST"},
                {"method": "line_range", "start": 3, "end": 4, "chunk_type": "REST"},
            ]
        }
    )
    client = FakeChunkingClient(
        {
            "0": {
                "chunks": [
                    {"method": "line_range", "start": 1, "end": 1},
                    {"method": "line_range", "start": 2, "end": 2},
                ]
            },
            "1": {
                "chunks": [
                    {"method": "line_range", "start": 1, "end": 1},
                    {"method": "line_range", "start": 2, "end": 2},
                ]
            },
        }
    )

    result = asyncio.run(
        rechunk_oversized(
            text,
            initial_template,
            client,
            max_chars=15,
            max_depth=3,
            parallelism=4,
            validation_retries=1,
        )
    )

    assert client.max_inflight >= 2
    assert [chunk.content for chunk in result.chunks] == [
        "alpha left",
        "alpha right",
        "beta left",
        "beta right",
    ]
    assert result.template.model_dump()["chunks"][0]["children"][0]["start"] == 1
    assert result.template.model_dump()["chunks"][1]["children"][1]["end"] == 4


def test_failed_parallel_branch_keeps_successful_patch():
    text = "alpha left\nalpha right\nbeta left\nbeta right"
    initial_template = ChunkingTemplate.model_validate(
        {
            "chunks": [
                {"method": "line_range", "start": 1, "end": 2, "chunk_type": "REST"},
                {"method": "line_range", "start": 3, "end": 4, "chunk_type": "REST"},
            ]
        }
    )
    client = FakeChunkingClient(
        {
            "0": {
                "chunks": [
                    {"method": "line_range", "start": 1, "end": 1},
                    {"method": "line_range", "start": 2, "end": 2},
                ]
            },
            "1": None,
        }
    )

    result = asyncio.run(
        rechunk_oversized(
            text,
            initial_template,
            client,
            max_chars=15,
            max_depth=3,
            parallelism=4,
            validation_retries=1,
        )
    )

    assert [chunk.content for chunk in result.chunks] == [
        "alpha left",
        "alpha right",
        "beta left\nbeta right",
    ]
    template_dict = result.template.model_dump()
    assert "children" in template_dict["chunks"][0]
    assert template_dict["chunks"][1]["children"] is None


def test_rechunking_preserves_heading_lines_on_existing_parent_rules():
    text = "\n".join(
        [
            "Manual Section Heading",
            "alpha left is long enough",
            "alpha right is also long enough",
            "beta left is long enough",
            "beta right is also long enough",
        ]
    )
    initial_template = ChunkingTemplate.model_validate(
        {
            "chunks": [
                {
                    "method": "line_range",
                    "start": 1,
                    "end": 5,
                    "heading_lines": 1,
                    "chunk_type": "REST",
                    "children": [
                        {
                            "method": "line_range",
                            "start": 2,
                            "end": 5,
                        }
                    ],
                }
            ]
        }
    )
    client = FakeChunkingClient(
        {
            "0.0": {
                "chunks": [
                    {"method": "line_range", "start": 1, "end": 2},
                    {"method": "line_range", "start": 3, "end": 4},
                ]
            },
        }
    )

    result = asyncio.run(
        rechunk_oversized(
            text,
            initial_template,
            client,
            max_chars=25,
            max_depth=3,
            parallelism=2,
            validation_retries=1,
        )
    )

    template_dict = result.template.model_dump()
    assert template_dict["chunks"][0]["heading_lines"] == 1

    assert [chunk.content for chunk in result.chunks] == [
        "alpha left is long enough\nalpha right is also long enough",
        "beta left is long enough\nbeta right is also long enough",
    ]
    assert all(chunk.breadcrumb == ["Manual Section Heading"] for chunk in result.chunks)


def test_single_line_oversized_chunk_does_not_trigger_rechunk():
    text = "x" * 50
    initial_template = ChunkingTemplate.model_validate(
        {
            "chunks": [
                {"method": "line_range", "start": 1, "end": 1, "chunk_type": "REST"},
            ]
        }
    )
    client = FakeChunkingClient(
        {
            "0": {
                "chunks": [
                    {"method": "line_range", "start": 1, "end": 1},
                ]
            },
        }
    )

    result = asyncio.run(
        rechunk_oversized(
            text,
            initial_template,
            client,
            max_chars=15,
            max_depth=3,
            parallelism=4,
            validation_retries=1,
        )
    )

    assert client.calls == []
    assert [chunk.content for chunk in result.chunks] == [text]
    assert result.template.model_dump() == initial_template.model_dump()


def test_heading_children_are_preserved_in_rechunker_rule_tree():
    text = "\n".join(
        [
            "8.1 Warranty Conditions",
            "a) Alpha item",
            "i) Roman one",
            "ii) Roman two",
            "b) Beta item",
            "i) Roman three",
            "8.2 Warranty Exclusions",
            "a) Gamma item",
            "i) Roman four",
        ]
    )
    template = ChunkingTemplate.model_validate(
        {
            "chunks": [
                {
                    "method": "predefined_split",
                    "pattern_name": "DECIMAL_SUB_CLAUSE",
                    "heading_lines": 1,
                    "chunk_type": "REST",
                    "children": [
                        {
                            "method": "predefined_split",
                            "pattern_name": "LETTER_SUB_CLAUSE",
                            "children": [
                                {
                                    "method": "predefined_split",
                                    "pattern_name": "ROMAN_NUMERAL",
                                }
                            ],
                        }
                    ],
                }
            ]
        }
    )

    chunks = ChunkingExecutor(template).execute(text)

    # No more separate HEADING chunks -- heading text stays in the parent chunk
    # The top-level chunks should be the two decimal sub-clauses
    assert len(chunks) == 2

    # First chunk: heading_line_count=1, heading text in content
    assert chunks[0].heading_line_count == 1
    assert chunks[0].content.startswith("8.1 Warranty Conditions")

    # Leaf children should have breadcrumbs with the parent heading
    from agentic_chunker.core.rechunker import _collect_leaves
    leaves = _collect_leaves(chunks)

    # No chunk should have chunk_type == "HEADING"
    assert all(leaf.chunk_type != "HEADING" for leaf in leaves)

    # Leaf chunks under 8.1 should have breadcrumb ["8.1 Warranty Conditions"]
    roman_one = [l for l in leaves if "Roman one" in l.content][0]
    assert roman_one.breadcrumb == ["8.1 Warranty Conditions"]

    # Leaf chunks under 8.2 should have breadcrumb ["8.2 Warranty Exclusions"]
    roman_four = [l for l in leaves if "Roman four" in l.content][0]
    assert roman_four.breadcrumb == ["8.2 Warranty Exclusions"]


def test_heading_children_fallback_to_body_chunk_when_nested_split_finds_nothing():
    text = "\n".join(
        [
            "8.1 Warranty Conditions",
            "Body line one",
            "Body line two",
        ]
    )
    template = ChunkingTemplate.model_validate(
        {
            "chunks": [
                {
                    "method": "predefined_split",
                    "pattern_name": "DECIMAL_SUB_CLAUSE",
                    "heading_lines": 1,
                    "chunk_type": "REST",
                    "children": [
                        {
                            "method": "predefined_split",
                            "pattern_name": "LETTER_SUB_CLAUSE",
                        }
                    ],
                }
            ]
        }
    )

    chunks = ChunkingExecutor(template).execute(text)

    # When children produce nothing, the chunk stays as a leaf with full
    # content (heading + body) and heading_line_count set.
    assert len(chunks) == 1
    assert chunks[0].heading_line_count == 1
    assert chunks[0].content == "8.1 Warranty Conditions\nBody line one\nBody line two"
    assert chunks[0].breadcrumb == []
    # No separate heading child
    assert not chunks[0].children


def test_no_heading_children_keep_nested_depth_and_validation_still_passes():
    text = "\n".join(
        [
            "a) First item",
            "b) Second item",
        ]
    )
    template = ChunkingTemplate.model_validate(
        {
            "chunks": [
                {
                    "method": "line_range",
                    "start": 1,
                    "end": 2,
                    "children": [
                        {
                            "method": "predefined_split",
                            "pattern_name": "LETTER_SUB_CLAUSE",
                        }
                    ],
                }
            ]
        }
    )

    chunks = ChunkingExecutor(template).execute(text)
    ctx = ValidationContext(
        template=template,
        text=text,
        lines=text.split("\n"),
        line_count=2,
        chunks=chunks,
    )

    assert [chunk.depth for chunk in chunks] == [1, 1]
    assert TotalLineCoverageRule(min_coverage=1.0).check(ctx) == []
    assert MinimumChunkCountRule(min_lines_for_check=1, min_chunks=2).check(ctx) == []


def test_nested_heading_lines_produces_multi_level_breadcrumbs():
    """Two levels of heading_lines produce correct breadcrumbs on leaves.

    The breadcrumb contains ancestor headings ABOVE the chunk. The chunk's
    own heading text (first heading_line_count lines) is not duplicated in
    the breadcrumb — it's already in the content. The full heading trail is
    ``breadcrumb + [content[:heading_line_count]]``.
    """
    text = "\n".join(
        [
            "1. Main Section",
            "1.1 Sub Section",
            "Content line A",
            "Content line B",
            "1.2 Sub Section Two",
            "Content line C",
        ]
    )
    template = ChunkingTemplate.model_validate(
        {
            "chunks": [
                {
                    "method": "regex_split",
                    "pattern": r"^\d+\.\s",
                    "heading_lines": 1,
                    "chunk_type": "REST",
                    "children": {
                        "rule": {
                            "method": "regex_split",
                            "pattern": r"^\d+\.\d+\s",
                            "heading_lines": 1,
                        }
                    },
                }
            ]
        }
    )

    chunks = ChunkingExecutor(template).execute(text)
    from agentic_chunker.core.rechunker import _collect_leaves
    leaves = _collect_leaves(chunks)

    # Leaf containing "Content line A" has breadcrumb from the parent heading.
    # Its own heading ("1.1 Sub Section") is in the content at heading_line_count=1.
    leaf_a = [l for l in leaves if "Content line A" in l.content][0]
    assert leaf_a.breadcrumb == ["1. Main Section"]
    assert leaf_a.heading_line_count == 1
    assert leaf_a.content.startswith("1.1 Sub Section")

    leaf_c = [l for l in leaves if "Content line C" in l.content][0]
    assert leaf_c.breadcrumb == ["1. Main Section"]
    assert leaf_c.heading_line_count == 1
    assert leaf_c.content.startswith("1.2 Sub Section Two")


def test_entire_chunk_is_heading_keeps_inherited_chunk_type():
    """When heading_lines >= chunk line count, chunk_type stays inherited (not HEADING)."""
    text = "\n".join(
        [
            "Section A Title",
            "Section B Title",
        ]
    )
    template = ChunkingTemplate.model_validate(
        {
            "chunks": [
                {
                    "method": "regex_split",
                    "pattern": r"^Section",
                    "heading_lines": 1,
                    "chunk_type": "REST",
                }
            ]
        }
    )

    chunks = ChunkingExecutor(template).execute(text)

    # Each chunk is a single line matching the heading count
    for chunk in chunks:
        assert chunk.heading_line_count == 1
        assert chunk.chunk_type == "REST"  # NOT "HEADING"


def test_rechunked_chunks_inherit_parent_breadcrumb_prefix():
    """Rechunker uses executor for final materialization, inheriting breadcrumbs."""
    text = "\n".join(
        [
            "Chapter 1",
            "alpha left",
            "alpha right",
            "Chapter 2",
            "beta left",
            "beta right",
        ]
    )
    initial_template = ChunkingTemplate.model_validate(
        {
            "chunks": [
                {
                    "method": "regex_split",
                    "pattern": r"^Chapter \d+",
                    "heading_lines": 1,
                    "chunk_type": "REST",
                }
            ]
        }
    )

    # No rechunking needed here (small chunks), but we verify
    # the executor output has correct breadcrumbs
    chunks = ChunkingExecutor(initial_template).execute(text)
    from agentic_chunker.core.rechunker import _collect_leaves
    leaves = _collect_leaves(chunks)

    # Leaf chunks should have headings as breadcrumb entries
    assert len(leaves) == 2
    assert leaves[0].breadcrumb == []
    assert leaves[0].heading_line_count == 1
    assert "Chapter 1" in leaves[0].content
    assert "alpha left" in leaves[0].content


def test_heading_line_count_set_correctly_on_leaf_chunks():
    """heading_line_count is set on leaf chunks that have heading_lines configured."""
    text = "\n".join(
        [
            "Section Title",
            "Body content here",
            "More body content",
        ]
    )
    template = ChunkingTemplate.model_validate(
        {
            "chunks": [
                {
                    "method": "line_range",
                    "start": 1,
                    "chunk_type": "REST",
                    "children": {
                        "rule": {
                            "method": "regex_split",
                            "pattern": r"^Section",
                            "heading_lines": 1,
                        }
                    },
                }
            ]
        }
    )

    chunks = ChunkingExecutor(template).execute(text)
    from agentic_chunker.core.rechunker import _collect_leaves
    leaves = _collect_leaves(chunks)

    assert len(leaves) == 1
    assert leaves[0].heading_line_count == 1
    assert leaves[0].content == "Section Title\nBody content here\nMore body content"
    assert leaves[0].breadcrumb == []


def test_line_range_heading_lines_set_metadata_on_leaf_chunk():
    """line_range supports heading_lines directly for manually carved sections."""
    text = "\n".join(
        [
            "Manual Section Heading",
            "First body line",
            "Second body line",
        ]
    )
    template = ChunkingTemplate.model_validate(
        {
            "chunks": [
                {
                    "method": "line_range",
                    "start": 1,
                    "end": 3,
                    "heading_lines": 1,
                    "chunk_type": "REST",
                }
            ]
        }
    )

    chunks = ChunkingExecutor(template).execute(text)

    assert len(chunks) == 1
    assert chunks[0].heading_line_count == 1
    assert chunks[0].breadcrumb == []
    assert chunks[0].content == text


def test_line_range_heading_lines_apply_children_to_body_only():
    """Children of a line_range with heading_lines inherit breadcrumb context."""
    text = "\n".join(
        [
            "Manual Section Heading",
            "Child One",
            "Body One",
            "Child Two",
            "Body Two",
        ]
    )
    template = ChunkingTemplate.model_validate(
        {
            "chunks": [
                {
                    "method": "line_range",
                    "start": 1,
                    "end": 5,
                    "heading_lines": 1,
                    "chunk_type": "REST",
                    "children": [
                        {
                            "method": "line_range",
                            "start": 2,
                            "end": 3,
                        },
                        {
                            "method": "line_range",
                            "start": 4,
                            "end": 5,
                        },
                    ],
                }
            ]
        }
    )

    chunks = ChunkingExecutor(template).execute(text)
    from agentic_chunker.core.rechunker import _collect_leaves

    leaves = _collect_leaves(chunks)

    assert len(leaves) == 2
    assert [leaf.content for leaf in leaves] == ["Child One\nBody One", "Child Two\nBody Two"]
    assert all(leaf.breadcrumb == ["Manual Section Heading"] for leaf in leaves)
    assert all(leaf.heading_line_count == 0 for leaf in leaves)
