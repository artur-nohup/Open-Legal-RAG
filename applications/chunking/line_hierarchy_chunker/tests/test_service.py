from __future__ import annotations

import pytest

from line_hierarchy_chunker.core.service import ChunkerConfig, LineHierarchyChunker
from line_hierarchy_chunker.llm.models import FragmentBoundaryResponse, NextLevelResponse, ScopeSegment


class RecursiveFakeClient:
    async def detect_next_level(
        self,
        text: str,
        *,
        depth: int,
        global_start_line: int,
        global_end_line: int,
        token_estimate: int,
        catalog_path: str | None = None,
        custom_chunk_types: list[dict] | None = None,
        additional_prompt: str | None = None,
        current_chunk_type: str | None = None,
        stop_chunk_types: set[str] | None = None,
    ) -> NextLevelResponse:
        if text.count("\n") == 5 and text.startswith("1. Definitions"):
            return NextLevelResponse(
                should_split=True,
                level_name="section",
                segments=[
                    ScopeSegment(start_line=1, end_line=3, label="Definitions", pattern_family="numbered"),
                    ScopeSegment(start_line=4, end_line=6, label="Duties", pattern_family="numbered"),
                ],
            )

        if text.count("\n") == 2 and text.startswith("1. Definitions\n1.1 Alpha"):
            return NextLevelResponse(
                should_split=True,
                level_name="subsection",
                segments=[
                    ScopeSegment(start_line=1, end_line=2, label="Alpha", pattern_family="decimal"),
                    ScopeSegment(start_line=3, end_line=3, label="Beta", pattern_family="decimal"),
                ],
            )

        if text.count("\n") == 2 and text.startswith("2. Duties\n2.1 Gamma"):
            return NextLevelResponse(
                should_split=True,
                level_name="subsection",
                segments=[
                    ScopeSegment(start_line=1, end_line=2, label="Gamma", pattern_family="decimal"),
                    ScopeSegment(start_line=3, end_line=3, label="Delta", pattern_family="decimal"),
                ],
            )

        return NextLevelResponse(should_split=False, level_name=None, segments=[])

    async def split_single_line(
        self,
        text: str,
        *,
        line_number: int,
        token_estimate: int,
        split_threshold_tokens: int,
        catalog_path: str | None = None,
    ) -> FragmentBoundaryResponse:
        raise AssertionError("split_single_line should not be used in this test")


class FragmentFakeClient:
    async def detect_next_level(
        self,
        text: str,
        *,
        depth: int,
        global_start_line: int,
        global_end_line: int,
        token_estimate: int,
        catalog_path: str | None = None,
        custom_chunk_types: list[dict] | None = None,
        additional_prompt: str | None = None,
        current_chunk_type: str | None = None,
        stop_chunk_types: set[str] | None = None,
    ) -> NextLevelResponse:
        raise AssertionError("detect_next_level should not be used for a single-line test")

    async def split_single_line(
        self,
        text: str,
        *,
        line_number: int,
        token_estimate: int,
        split_threshold_tokens: int,
        catalog_path: str | None = None,
    ) -> FragmentBoundaryResponse:
        return FragmentBoundaryResponse(
            should_split=True,
            boundaries=["Second obligation", "Third obligation"],
        )


class NormalizedFragmentFakeClient:
    async def detect_next_level(
        self,
        text: str,
        *,
        depth: int,
        global_start_line: int,
        global_end_line: int,
        token_estimate: int,
        catalog_path: str | None = None,
        custom_chunk_types: list[dict] | None = None,
        additional_prompt: str | None = None,
        current_chunk_type: str | None = None,
        stop_chunk_types: set[str] | None = None,
    ) -> NextLevelResponse:
        raise AssertionError("detect_next_level should not be used for a single-line test")

    async def split_single_line(
        self,
        text: str,
        *,
        line_number: int,
        token_estimate: int,
        split_threshold_tokens: int,
        catalog_path: str | None = None,
    ) -> FragmentBoundaryResponse:
        return FragmentBoundaryResponse(
            should_split=True,
            boundaries=["(x)\x00ein Verkäufer; ", "Third fragment"],
        )


class WarrantyFakeClient:
    def __init__(self) -> None:
        self.detect_calls: list[tuple[str, str | None]] = []

    async def detect_next_level(
        self,
        text: str,
        *,
        depth: int,
        global_start_line: int,
        global_end_line: int,
        token_estimate: int,
        catalog_path: str | None = None,
        custom_chunk_types: list[dict] | None = None,
        additional_prompt: str | None = None,
        current_chunk_type: str | None = None,
        stop_chunk_types: set[str] | None = None,
    ) -> NextLevelResponse:
        self.detect_calls.append((text, current_chunk_type))

        if text == "\n".join(
            [
                "Intro",
                "Seller Warranties",
                "9.1 Authority",
                "9.2 Capacity",
                "Closing",
            ]
        ):
            return NextLevelResponse(
                should_split=True,
                level_name="section",
                segments=[
                    ScopeSegment(start_line=1, end_line=1, label="Before", pattern_family="paragraph", chunk_type="REST"),
                    ScopeSegment(start_line=2, end_line=4, label="Warranties", pattern_family="heading", chunk_type="WARRANTY"),
                    ScopeSegment(start_line=5, end_line=5, label="After", pattern_family="paragraph", chunk_type="REST"),
                ],
            )

        if text == "\n".join(
            [
                "Seller Warranties",
                "9.1 Authority",
                "9.2 Capacity",
            ]
        ):
            return NextLevelResponse(
                should_split=True,
                level_name="subsection",
                segments=[
                    ScopeSegment(start_line=1, end_line=2, label="Authority", pattern_family="numbered", chunk_type="WARRANTY"),
                    ScopeSegment(start_line=3, end_line=3, label="Capacity", pattern_family="numbered", chunk_type="WARRANTY"),
                ],
            )

        if text == "\n".join(
            [
                "Seller Warranties",
                "9.1 Authority",
            ]
        ):
            return NextLevelResponse(
                should_split=True,
                level_name="item",
                segments=[
                    ScopeSegment(start_line=1, end_line=1, label="Heading", pattern_family="heading", chunk_type="WARRANTY"),
                    ScopeSegment(start_line=2, end_line=2, label="Authority", pattern_family="decimal", chunk_type="WARRANTY"),
                ],
            )

        return NextLevelResponse(should_split=False, level_name=None, segments=[])

    async def split_single_line(
        self,
        text: str,
        *,
        line_number: int,
        token_estimate: int,
        split_threshold_tokens: int,
        catalog_path: str | None = None,
    ) -> FragmentBoundaryResponse:
        return FragmentBoundaryResponse(should_split=False, boundaries=[])


class FailingFragmentFallbackClient:
    async def detect_next_level(
        self,
        text: str,
        *,
        depth: int,
        global_start_line: int,
        global_end_line: int,
        token_estimate: int,
        catalog_path: str | None = None,
        custom_chunk_types: list[dict] | None = None,
        additional_prompt: str | None = None,
        current_chunk_type: str | None = None,
        stop_chunk_types: set[str] | None = None,
    ) -> NextLevelResponse:
        raise AssertionError("detect_next_level should not be used for a single-line test")

    async def split_single_line(
        self,
        text: str,
        *,
        line_number: int,
        token_estimate: int,
        split_threshold_tokens: int,
        catalog_path: str | None = None,
    ) -> FragmentBoundaryResponse:
        raise ValueError("fragment validation failed")


@pytest.mark.asyncio
async def test_recursive_line_first_chunking() -> None:
    text = "\n".join(
        [
            "1. Definitions",
            "1.1 Alpha",
            "1.2 Beta",
            "2. Duties",
            "2.1 Gamma",
            "2.2 Delta",
        ]
    )
    chunker = LineHierarchyChunker(
        client=RecursiveFakeClient(),
        config=ChunkerConfig(
            split_threshold_tokens=3,
            max_depth=4,
            discovery_parallelism=8,
        ),
    )

    run = await chunker.chunk_text(text)
    leaves = run.leaf_nodes()

    assert [leaf.label for leaf in leaves] == ["Alpha", "Beta", "Gamma", "Delta"]
    assert [leaf.hierarchy_path for leaf in leaves] == ["0.0.0", "0.0.1", "0.1.0", "0.1.1"]
    assert run.stats.line_level_calls == 5
    assert run.stats.fragment_calls == 0


@pytest.mark.asyncio
async def test_single_line_fragment_split_tracks_char_offsets() -> None:
    text = "First obligation; Second obligation; Third obligation"
    chunker = LineHierarchyChunker(
        client=FragmentFakeClient(),
        config=ChunkerConfig(
            split_threshold_tokens=10,
            max_depth=3,
            discovery_parallelism=4,
        ),
    )

    run = await chunker.chunk_text(text)
    leaves = run.leaf_nodes()

    assert [leaf.content for leaf in leaves] == [
        "First obligation; ",
        "Second obligation; ",
        "Third obligation",
    ]
    assert all(leaf.start_line == 1 and leaf.end_line == 1 for leaf in leaves)
    assert [text[leaf.start_char:leaf.end_char] for leaf in leaves] == [leaf.content for leaf in leaves]
    assert run.stats.line_level_calls == 0
    assert run.stats.fragment_calls == 1


@pytest.mark.asyncio
async def test_single_line_fragment_split_normalizes_control_chars() -> None:
    text = "First fragment; (x)\u00A0ein Verkäufer; Third fragment"
    chunker = LineHierarchyChunker(
        client=NormalizedFragmentFakeClient(),
        config=ChunkerConfig(
            split_threshold_tokens=5,
            max_depth=3,
            discovery_parallelism=4,
        ),
    )

    run = await chunker.chunk_text(text)
    leaves = run.leaf_nodes()

    assert [leaf.content for leaf in leaves] == [
        "First fragment; ",
        "(x)\u00A0ein Verkäufer; ",
        "Third fragment",
    ]
    assert [text[leaf.start_char:leaf.end_char] for leaf in leaves] == [leaf.content for leaf in leaves]
    assert run.stats.fragment_calls == 1


@pytest.mark.asyncio
async def test_single_line_fragment_failure_keeps_original_line() -> None:
    text = "Warranty clause that stays whole"
    chunker = LineHierarchyChunker(
        client=FailingFragmentFallbackClient(),
        config=ChunkerConfig(
            split_threshold_tokens=5,
            max_depth=3,
            discovery_parallelism=4,
        ),
    )

    run = await chunker.chunk_text(text)
    leaves = run.leaf_nodes()

    assert [leaf.content for leaf in leaves] == [text]
    assert run.stats.fragment_calls == 1


@pytest.mark.asyncio
async def test_warranty_chunks_recurse_but_rest_chunks_stop() -> None:
    text = "\n".join(
        [
            "Intro",
            "Seller Warranties",
            "9.1 Authority",
            "9.2 Capacity",
            "Closing",
        ]
    )
    client = WarrantyFakeClient()
    chunker = LineHierarchyChunker(
        client=client,
        config=ChunkerConfig(
            split_threshold_tokens=9,
            max_depth=6,
            discovery_parallelism=8,
            stop_chunk_types=frozenset({"REST"}),
            force_atomic_chunk_types=frozenset({"WARRANTY"}),
            custom_chunk_types=(
                {"name": "WARRANTY", "description": "Warranty content"},
                {"name": "REST", "description": "Catch-all content"},
            ),
        ),
    )

    run = await chunker.chunk_text(text)
    leaves = run.leaf_nodes()

    assert [leaf.content for leaf in leaves] == [
        "Intro",
        "Seller Warranties",
        "9.1 Authority",
        "9.2 Capacity",
        "Closing",
    ]
    assert [leaf.chunk_type for leaf in leaves] == [
        "REST",
        "WARRANTY",
        "WARRANTY",
        "WARRANTY",
        "REST",
    ]
    assert run.stats.line_level_calls == 3
    assert run.stats.fragment_calls == 3
    assert [current_chunk_type for _, current_chunk_type in client.detect_calls] == [
        None,
        "WARRANTY",
        "WARRANTY",
    ]
