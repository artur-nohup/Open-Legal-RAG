"""Comprehensive tests for per-rule chunking configuration.

Tests cover:
  1. config.py helpers: extend_enums, build_merged_pattern_registry, build_prompt_with_custom_entries
  2. models.py build_models() factory
  3. executor.py pattern_registry parameter
  4. validation.py pattern_registry pass-through
  5. prompt_builder.py build_system_prompt with custom entries
  6. chunker.py chunk_document with config overrides

All tests are self-contained -- no external API calls, no database.
"""

from __future__ import annotations

import os
from enum import Enum
from unittest.mock import patch

import pytest

# ---------------------------------------------------------------------------
# 1. config.py helpers
# ---------------------------------------------------------------------------

from agentic_chunker.core.config import (
    CHUNK_TYPE_REGISTRY,
    PATTERN_REGISTRY,
    PROMPT,
    ChunkType,
    PredefinedPattern,
    build_merged_pattern_registry,
    build_prompt_with_custom_entries,
    extend_enums,
)


class TestExtendEnums:
    """Tests for extend_enums()."""

    def test_no_custom_entries_returns_defaults(self):
        """extend_enums() with no custom entries returns default enums unchanged."""
        ct, pp = extend_enums()
        assert ct is ChunkType
        assert pp is PredefinedPattern

    def test_none_args_returns_defaults(self):
        """extend_enums(None, None) returns default enums unchanged."""
        ct, pp = extend_enums(None, None)
        assert ct is ChunkType
        assert pp is PredefinedPattern

    def test_empty_lists_returns_defaults(self):
        """extend_enums([], []) returns default enums unchanged."""
        ct, pp = extend_enums([], [])
        assert ct is ChunkType
        assert pp is PredefinedPattern

    def test_custom_chunk_types_creates_extended_enum(self):
        """extend_enums() with custom chunk types REPLACES defaults — only custom + REST present."""
        custom_types = [
            {"name": "ANNEX", "description": "Document annexes"},
            {"name": "RECITAL", "description": "Recital paragraphs"},
        ]
        ct, pp = extend_enums(custom_chunk_types=custom_types)

        # Should have custom members + REST (always-present catch-all)
        assert hasattr(ct, "ANNEX")
        assert hasattr(ct, "RECITAL")
        assert hasattr(ct, "REST")
        assert ct["ANNEX"].value == "ANNEX"
        assert ct["RECITAL"].value == "RECITAL"
        assert len(ct) == 3  # ANNEX + RECITAL + REST

        # Default chunk types should NOT be present
        for default_name in CHUNK_TYPE_REGISTRY:
            if default_name == "REST":
                continue
            assert not hasattr(ct, default_name), f"Default member should be absent: {default_name}"

        # PredefinedPattern should still have all default members (presets are EXTEND)
        for default_name in PATTERN_REGISTRY:
            assert hasattr(pp, default_name)

    def test_custom_presets_creates_extended_enum(self):
        """extend_enums() with custom presets creates an extended pattern enum."""
        custom_presets = [
            {"name": "CUSTOM_SPLIT", "description": "Custom split pattern", "regex": r"^---$"},
        ]
        ct, pp = extend_enums(custom_presets=custom_presets)

        # Should have all default pattern members
        for default_name in PATTERN_REGISTRY:
            assert hasattr(pp, default_name), f"Missing default pattern member: {default_name}"

        # Should have the custom member
        assert hasattr(pp, "CUSTOM_SPLIT")
        assert pp["CUSTOM_SPLIT"].value == "CUSTOM_SPLIT"

    def test_both_custom_types_and_presets(self):
        """extend_enums() with both: chunk types REPLACED (+ REST), presets EXTENDED."""
        custom_types = [{"name": "SCHEDULE", "description": "Schedule sections"}]
        custom_presets = [
            {"name": "DASH_LINE", "description": "Dash separator", "regex": r"^-{3,}$"},
        ]
        ct, pp = extend_enums(custom_chunk_types=custom_types, custom_presets=custom_presets)

        # Chunk types: custom + REST
        assert hasattr(ct, "SCHEDULE")
        assert hasattr(ct, "REST")
        assert len(ct) == 2
        assert not hasattr(ct, "HEADER")

        # Presets: defaults + custom
        assert hasattr(pp, "DASH_LINE")
        assert hasattr(pp, "NUMBERED_CLAUSE_DOT")

    def test_extended_enums_are_string_enums(self):
        """Extended enums should be string-type enums (their value equals their name)."""
        custom_types = [{"name": "CUSTOM_TYPE", "description": "test"}]
        ct, _ = extend_enums(custom_chunk_types=custom_types)

        member = ct["CUSTOM_TYPE"]
        assert isinstance(member.value, str)
        assert member.value == "CUSTOM_TYPE"


class TestBuildMergedPatternRegistry:
    """Tests for build_merged_pattern_registry()."""

    def test_no_custom_presets_returns_default(self):
        """build_merged_pattern_registry() with no custom presets returns default registry."""
        result = build_merged_pattern_registry()
        assert result is PATTERN_REGISTRY

    def test_none_returns_default(self):
        result = build_merged_pattern_registry(None)
        assert result is PATTERN_REGISTRY

    def test_empty_list_returns_default(self):
        result = build_merged_pattern_registry([])
        assert result is PATTERN_REGISTRY

    def test_custom_presets_merged_in(self):
        """build_merged_pattern_registry() with custom presets merges them into the registry."""
        custom_presets = [
            {"name": "MY_PATTERN", "description": "test", "regex": r"^=+$"},
        ]
        result = build_merged_pattern_registry(custom_presets)

        # Default patterns still present
        for name in PATTERN_REGISTRY:
            assert name in result
            assert result[name] == PATTERN_REGISTRY[name]

        # Custom pattern present
        assert "MY_PATTERN" in result
        assert result["MY_PATTERN"] == r"^=+$"

    def test_custom_presets_override_existing(self):
        """Custom presets can override an existing default preset regex."""
        existing_name = list(PATTERN_REGISTRY.keys())[0]
        custom_presets = [
            {"name": existing_name, "description": "override", "regex": r"^OVERRIDE$"},
        ]
        result = build_merged_pattern_registry(custom_presets)
        assert result[existing_name] == r"^OVERRIDE$"

    def test_returns_new_dict(self):
        """build_merged_pattern_registry() returns a new dict, not the original."""
        custom_presets = [{"name": "X", "description": "x", "regex": "x"}]
        result = build_merged_pattern_registry(custom_presets)
        assert result is not PATTERN_REGISTRY


class TestBuildPromptWithCustomEntries:
    """Tests for build_prompt_with_custom_entries()."""

    def test_no_custom_entries_matches_default(self):
        """build_prompt_with_custom_entries() with no custom entries returns the default prompt."""
        result = build_prompt_with_custom_entries()
        assert result == PROMPT

    def test_custom_chunk_types_included(self):
        """Custom chunk types REPLACE defaults in prompt — only custom types + REST appear."""
        custom_types = [
            {"name": "ANNEX", "description": "Document annex sections"},
        ]
        result = build_prompt_with_custom_entries(custom_chunk_types=custom_types)
        assert "ANNEX" in result
        assert "Document annex sections" in result
        # REST always present as catch-all
        assert "- REST:" in result

        # Other default chunk types should NOT be in prompt
        for name in CHUNK_TYPE_REGISTRY:
            if name == "REST":
                continue
            assert f"- {name}:" not in result, f"Default chunk type {name} should be absent"

    def test_custom_presets_included(self):
        """Custom presets appear in the prompt output."""
        custom_presets = [
            {"name": "MY_SPLIT", "description": "Splits on equals signs", "regex": r"^=+$"},
        ]
        result = build_prompt_with_custom_entries(custom_presets=custom_presets)
        assert "MY_SPLIT" in result
        assert "Splits on equals signs" in result
        assert r"^=+$" in result

    def test_both_custom_types_and_presets_included(self):
        """Both custom chunk types and presets appear in the prompt output."""
        custom_types = [{"name": "EXHIBIT", "description": "Exhibit sections"}]
        custom_presets = [
            {"name": "EXHIBIT_SPLIT", "description": "Split on exhibit headers", "regex": r"^Exhibit\s"},
        ]
        result = build_prompt_with_custom_entries(
            custom_chunk_types=custom_types,
            custom_presets=custom_presets,
        )
        assert "EXHIBIT" in result
        assert "Exhibit sections" in result
        assert "EXHIBIT_SPLIT" in result
        assert "Split on exhibit headers" in result
        assert r"^Exhibit\s" in result

    def test_default_presets_still_present_with_custom_chunk_types(self):
        """Default presets remain when custom chunk types are provided (presets are EXTEND)."""
        custom_types = [{"name": "EXTRA", "description": "Extra type"}]
        result = build_prompt_with_custom_entries(custom_chunk_types=custom_types)

        # Default presets should still be present
        for name in list(PATTERN_REGISTRY.keys())[:3]:
            assert name in result, f"Default preset {name} missing from prompt"

    def test_default_presets_include_regexes(self):
        """Default preset entries show their regexes in the prompt."""
        result = build_prompt_with_custom_entries()
        assert r"^\s*\d+\.[\ \t]+\S" in result

    def test_default_chunk_types_absent_when_custom_provided(self):
        """Default chunk types are REPLACED when custom provided, except REST (always present)."""
        custom_types = [{"name": "EXTRA", "description": "Extra type"}]
        result = build_prompt_with_custom_entries(custom_chunk_types=custom_types)

        # REST always present
        assert "- REST:" in result

        # Other default chunk types should NOT be present
        for name in CHUNK_TYPE_REGISTRY:
            if name == "REST":
                continue
            assert f"- {name}:" not in result, f"Default chunk type {name} should be absent"


# ---------------------------------------------------------------------------
# 2. models.py build_models()
# ---------------------------------------------------------------------------

from agentic_chunker.core.models import (
    ChunkingTemplate,
    build_models,
)


class TestBuildModels:
    """Tests for build_models() factory."""

    def test_default_enums_returns_working_classes(self):
        """build_models() with default enums returns valid model classes."""
        Template, LineRange, RegexSplit, PredefinedSplit, ChunkRule = build_models()
        assert Template is not None
        assert LineRange is not None

    def test_default_models_can_parse_json(self):
        """Default models can parse a simple template JSON."""
        Template, *_ = build_models()

        data = {
            "chunks": [
                {"method": "line_range", "start": 1, "end": 10, "chunk_type": "REST"},
                {"method": "line_range", "start": 11, "end": None},
            ]
        }
        template = Template.model_validate(data)
        assert len(template.chunks) == 2
        assert template.chunks[0].chunk_type.value == "REST"

    def test_extended_enums_accept_custom_chunk_types(self):
        """build_models() with extended enums produces models that accept custom chunk type values."""
        custom_ct = [{"name": "ANNEX", "description": "Annex"}]
        ct_enum, pp_enum = extend_enums(custom_chunk_types=custom_ct)
        Template, *_ = build_models(ct_enum, pp_enum)

        data = {
            "chunks": [
                {"method": "line_range", "start": 1, "end": 5, "chunk_type": "ANNEX"},
            ]
        }
        template = Template.model_validate(data)
        assert template.chunks[0].chunk_type.value == "ANNEX"

    def test_extended_enums_accept_custom_predefined_patterns(self):
        """build_models() with extended enums produces models that accept custom pattern names."""
        custom_presets = [{"name": "MY_SPLIT", "description": "test", "regex": r"^test$"}]
        ct_enum, pp_enum = extend_enums(custom_presets=custom_presets)
        Template, _, _, PredefinedSplit, _ = build_models(ct_enum, pp_enum)

        data = {
            "chunks": [
                {"method": "predefined_split", "pattern_name": "MY_SPLIT"},
            ]
        }
        template = Template.model_validate(data)
        assert template.chunks[0].pattern_name.value == "MY_SPLIT"

    def test_extended_enums_reject_defaults_for_chunk_types(self):
        """Custom chunk types REPLACE defaults — HEADER rejected, REST still accepted."""
        custom_ct = [{"name": "ANNEX", "description": "Annex"}]
        custom_presets = [{"name": "MY_SPLIT", "description": "test", "regex": r"^test$"}]
        ct_enum, pp_enum = extend_enums(custom_chunk_types=custom_ct, custom_presets=custom_presets)
        Template, *_ = build_models(ct_enum, pp_enum)

        # Default chunk type "HEADER" should be rejected
        data = {
            "chunks": [
                {"method": "line_range", "start": 1, "end": 5, "chunk_type": "HEADER"},
            ]
        }
        with pytest.raises(Exception):
            Template.model_validate(data)

        # REST is always present as catch-all
        data_rest = {
            "chunks": [
                {"method": "line_range", "start": 1, "end": 5, "chunk_type": "REST"},
            ]
        }
        template = Template.model_validate(data_rest)
        assert template.chunks[0].chunk_type.value == "REST"

        # Default preset "NUMBERED_CLAUSE_DOT" should still be accepted (presets are EXTEND)
        data2 = {
            "chunks": [
                {"method": "predefined_split", "pattern_name": "NUMBERED_CLAUSE_DOT"},
            ]
        }
        template = Template.model_validate(data2)
        assert template.chunks[0].pattern_name.value == "NUMBERED_CLAUSE_DOT"

    def test_build_models_returns_five_classes(self):
        """build_models() returns exactly 5 classes."""
        result = build_models()
        assert len(result) == 5

    def test_custom_chunk_type_rejected_without_extension(self):
        """Default models reject unknown chunk type values."""
        Template, *_ = build_models()
        data = {
            "chunks": [
                {"method": "line_range", "start": 1, "end": 5, "chunk_type": "NONEXISTENT_TYPE"},
            ]
        }
        with pytest.raises(Exception):
            Template.model_validate(data)


# ---------------------------------------------------------------------------
# 3. executor.py pattern_registry
# ---------------------------------------------------------------------------

from agentic_chunker.core.executor import ChunkingExecutor


class TestExecutorPatternRegistry:
    """Tests for ChunkingExecutor with custom pattern_registry."""

    def _make_template(self, chunks_data: list[dict]) -> ChunkingTemplate:
        """Helper to build a ChunkingTemplate from raw dicts (uses default classes)."""
        return ChunkingTemplate.model_validate({"chunks": chunks_data})

    def test_default_pattern_registry_works(self):
        """ChunkingExecutor with default pattern_registry resolves default presets."""
        template = self._make_template([
            {"method": "predefined_split", "pattern_name": "NUMBERED_CLAUSE_DOT"},
        ])
        text = "Preamble text\n1. First clause\nSome body\n2. Second clause\nMore body"
        executor = ChunkingExecutor(template)
        chunks = executor.execute(text)
        assert len(chunks) >= 2

    def test_custom_pattern_registry_resolves_custom_preset(self):
        """ChunkingExecutor with custom pattern_registry resolves custom preset names."""
        custom_presets = [{"name": "DASH_SPLIT", "description": "Split on dashes", "regex": r"^---$"}]
        ct_enum, pp_enum = extend_enums(custom_presets=custom_presets)
        Template, *_ = build_models(ct_enum, pp_enum)

        template = Template.model_validate({
            "chunks": [
                {"method": "predefined_split", "pattern_name": "DASH_SPLIT"},
            ]
        })

        merged_registry = build_merged_pattern_registry(custom_presets)
        text = "First section\n---\nSecond section\n---\nThird section"
        executor = ChunkingExecutor(template, pattern_registry=merged_registry)
        chunks = executor.execute(text)
        assert len(chunks) >= 2

    def test_custom_pattern_registry_with_default_model_classes(self):
        """ChunkingExecutor with custom pattern_registry works when using default model classes.

        This is the workaround: use default ChunkingTemplate (which only accepts
        default preset names) but pass a custom registry that overrides the regex
        for an existing default preset.
        """
        # Override the regex for an existing default preset
        first_preset_name = list(PATTERN_REGISTRY.keys())[0]
        custom_presets = [
            {"name": first_preset_name, "description": "overridden", "regex": r"^---$"},
        ]
        merged_registry = build_merged_pattern_registry(custom_presets)

        template = self._make_template([
            {"method": "predefined_split", "pattern_name": first_preset_name},
        ])
        text = "First section\n---\nSecond section\n---\nThird section"
        executor = ChunkingExecutor(template, pattern_registry=merged_registry)
        chunks = executor.execute(text)
        assert len(chunks) >= 2

    def test_custom_pattern_registry_still_resolves_defaults(self):
        """ChunkingExecutor with custom pattern_registry can still resolve default presets."""
        custom_presets = [{"name": "MY_PATTERN", "description": "test", "regex": r"^xxx$"}]
        merged_registry = build_merged_pattern_registry(custom_presets)

        template = self._make_template([
            {"method": "predefined_split", "pattern_name": "NUMBERED_CLAUSE_DOT"},
        ])
        text = "Preamble\n1. First clause\nBody\n2. Second clause\nBody"
        executor = ChunkingExecutor(template, pattern_registry=merged_registry)
        chunks = executor.execute(text)
        assert len(chunks) >= 2

    def test_missing_pattern_raises_key_error(self):
        """ChunkingExecutor raises KeyError when a pattern name is not in the registry."""
        custom_presets = [{"name": "FAKE_PATTERN", "description": "x", "regex": "x"}]
        ct_enum, pp_enum = extend_enums(custom_presets=custom_presets)
        Template, *_ = build_models(ct_enum, pp_enum)

        template = Template.model_validate({
            "chunks": [
                {"method": "predefined_split", "pattern_name": "FAKE_PATTERN"},
            ]
        })
        # Use a registry that does NOT have FAKE_PATTERN
        executor = ChunkingExecutor(template, pattern_registry=PATTERN_REGISTRY)
        with pytest.raises(KeyError):
            executor.execute("some text\nmore text")


# ---------------------------------------------------------------------------
# 4. validation.py pattern_registry pass-through
# ---------------------------------------------------------------------------

from agentic_chunker.core.validation import Validator


class TestValidatorPatternRegistry:
    """Tests for Validator with custom pattern_registry."""

    def test_validator_with_no_registry_uses_defaults(self):
        """Validator with no pattern_registry uses the default PATTERN_REGISTRY."""
        v = Validator()
        assert v._pattern_registry is None
        # Validate a template using a default preset -- should work
        template = ChunkingTemplate.model_validate({
            "chunks": [
                {"method": "predefined_split", "pattern_name": "NUMBERED_CLAUSE_DOT"},
            ]
        })
        text = "Header\n1. First clause\nBody\n2. Second clause\nBody"
        result = v.validate(template, text)
        # Should not have execution_failed error
        assert not any(e.rule_name == "execution_failed" for e in result.errors)

    def test_validator_with_custom_registry_and_build_models(self):
        """Validator with custom pattern_registry passes it to ChunkingExecutor."""
        custom_presets = [{"name": "TRIPLE_DASH", "description": "dashes", "regex": r"^---$"}]
        merged_registry = build_merged_pattern_registry(custom_presets)
        ct_enum, pp_enum = extend_enums(custom_presets=custom_presets)
        Template, *_ = build_models(ct_enum, pp_enum)

        template = Template.model_validate({
            "chunks": [
                {"method": "predefined_split", "pattern_name": "TRIPLE_DASH"},
            ]
        })
        text = "First part\n---\nSecond part\n---\nThird part"
        v = Validator(pattern_registry=merged_registry)
        result = v.validate(template, text)
        # No execution error -- the custom pattern should resolve
        assert not any(e.rule_name == "execution_failed" for e in result.errors)

    def test_validator_with_custom_registry_passes_to_executor(self):
        """Validator with custom pattern_registry passes it to ChunkingExecutor.

        Uses default ChunkingTemplate (overriding an existing preset's regex)
        to avoid the build_models isinstance bug.
        """
        # Override NUMBERED_CLAUSE_PAREN regex to match --- lines
        custom_presets = [
            {"name": "NUMBERED_CLAUSE_PAREN", "description": "overridden", "regex": r"^---$"},
        ]
        merged_registry = build_merged_pattern_registry(custom_presets)

        template = ChunkingTemplate.model_validate({
            "chunks": [
                {"method": "predefined_split", "pattern_name": "NUMBERED_CLAUSE_PAREN"},
            ]
        })
        text = "First part\n---\nSecond part\n---\nThird part"
        v = Validator(pattern_registry=merged_registry)
        result = v.validate(template, text)
        # No execution error -- the overridden pattern should resolve via merged registry
        assert not any(e.rule_name == "execution_failed" for e in result.errors)

    def test_validator_without_custom_registry_fails_on_custom_preset(self):
        """Validator without custom registry fails when template uses a custom preset name."""
        custom_presets = [{"name": "TRIPLE_DASH", "description": "dashes", "regex": r"^---$"}]
        ct_enum, pp_enum = extend_enums(custom_presets=custom_presets)
        Template, *_ = build_models(ct_enum, pp_enum)

        template = Template.model_validate({
            "chunks": [
                {"method": "predefined_split", "pattern_name": "TRIPLE_DASH"},
            ]
        })
        text = "First part\n---\nSecond part"
        v = Validator()  # No custom registry
        result = v.validate(template, text)
        # Should have an execution_failed error since the pattern cannot be resolved
        assert any(e.rule_name == "execution_failed" for e in result.errors)


# ---------------------------------------------------------------------------
# 5. prompt_builder.py
# ---------------------------------------------------------------------------

from agentic_chunker.llm.prompt_builder import build_system_prompt


class TestBuildSystemPrompt:
    """Tests for build_system_prompt() with custom entries."""

    def test_no_custom_entries_returns_default_prompt(self):
        """build_system_prompt() without custom entries returns the default PROMPT."""
        result = build_system_prompt()
        assert result == PROMPT

    def test_learned_presets_appended(self):
        """build_system_prompt() with learned_presets appends them."""
        learned = [{"number": 1, "pattern": r"^\d+\.", "usage_count": 5}]
        result = build_system_prompt(learned_presets=learned)
        assert "Learned patterns" in result
        assert r"^\d+\." in result
        assert "used 5x" in result

    def test_custom_types_included_in_prompt(self):
        """build_system_prompt() with custom_chunk_types includes them."""
        custom_types = [{"name": "EXHIBIT", "description": "Exhibit sections"}]
        result = build_system_prompt(custom_chunk_types=custom_types)
        assert "EXHIBIT" in result
        assert "Exhibit sections" in result

    def test_custom_presets_included_in_prompt(self):
        """build_system_prompt() with custom_presets includes them."""
        custom_presets = [
            {"name": "ARTICLE_SPLIT", "description": "Split on article headers", "regex": r"^Article\s+\d+"},
        ]
        result = build_system_prompt(custom_presets=custom_presets)
        assert "ARTICLE_SPLIT" in result
        assert "Split on article headers" in result
        assert r"^Article\s+\d+" in result

    def test_custom_entries_combined_with_learned(self):
        """build_system_prompt() with both custom entries and learned presets includes all."""
        custom_types = [{"name": "ANNEX", "description": "Annex"}]
        custom_presets = [{"name": "ANNEX_SPLIT", "description": "Split", "regex": "^Annex"}]
        learned = [{"number": 1, "pattern": r"^\d+\)", "usage_count": 3}]
        result = build_system_prompt(
            learned_presets=learned,
            custom_chunk_types=custom_types,
            custom_presets=custom_presets,
        )
        assert "ANNEX" in result
        assert "ANNEX_SPLIT" in result
        assert "Learned patterns" in result

    def test_default_presets_still_in_custom_prompt(self):
        """Default presets remain when custom chunk types are added (presets are EXTEND)."""
        custom_types = [{"name": "EXTRA", "description": "Extra"}]
        result = build_system_prompt(custom_chunk_types=custom_types)
        # Default presets should still be present
        assert "NUMBERED_CLAUSE_DOT" in result
        # REST always present as catch-all
        assert "- REST:" in result

        # Other default chunk types should NOT be present (chunk types are REPLACE)
        for name in CHUNK_TYPE_REGISTRY:
            if name == "REST":
                continue
            assert f"- {name}:" not in result, f"Default chunk type {name} should be absent"


# ---------------------------------------------------------------------------
# 6. chunker.py
# ---------------------------------------------------------------------------

from agentic_chunker.llm.provider_settings import (
    resolve_provider_settings,
    resolve_rechunk_provider_settings,
)
from chunking_worker.chunker import _fixed_chunk, chunk_document


class TestFixedChunk:
    """Tests for _fixed_chunk() helper."""

    def test_default_chunk_lines(self):
        """_fixed_chunk() uses FIXED_CHUNK_LINES from env when no parameter given."""
        text = "\n".join([f"line {i}" for i in range(100)])
        result = _fixed_chunk(text)
        # Default is 30 lines per chunk (from module-level FIXED_CHUNK_LINES)
        assert result["chunking_mode"] == "fixed"
        assert result["chunk_count"] > 0
        # Each chunk (except possibly the last) should have FIXED_CHUNK_LINES lines
        first_chunk = result["chunks"][0]
        first_chunk_lines = first_chunk["content"].split("\n")
        # Should match the module default (30, unless env var changed it)
        from chunking_worker.chunker import FIXED_CHUNK_LINES as default_lines
        assert len(first_chunk_lines) == default_lines

    def test_custom_chunk_lines_parameter(self):
        """_fixed_chunk() with chunk_lines=10 produces 10-line chunks."""
        text = "\n".join([f"line {i}" for i in range(50)])
        result = _fixed_chunk(text, chunk_lines=10)
        assert result["chunk_count"] == 5
        for chunk in result["chunks"]:
            lines = chunk["content"].split("\n")
            assert len(lines) <= 10

    def test_chunk_metadata(self):
        """_fixed_chunk() chunks have correct metadata fields."""
        text = "line 1\nline 2\nline 3\nline 4\nline 5"
        result = _fixed_chunk(text, chunk_lines=2)
        first = result["chunks"][0]
        assert first["chunk_index"] == 0
        assert first["start_line"] == 1
        assert first["end_line"] == 2
        assert first["depth"] == 0
        assert first["rule_type"] == "fixed_split"
        assert first["chunk_type"] == "BODY"
        assert "every 2 lines" in first["pattern_used"]

    def test_template_is_none(self):
        """_fixed_chunk() sets template to None."""
        result = _fixed_chunk("hello\nworld", chunk_lines=5)
        assert result["template"] is None


class TestChunkDocument:
    """Tests for chunk_document() with config overrides."""

    def test_config_none_falls_back_to_env(self):
        """chunk_document() with config=None falls back to CHUNKING_MODE env var."""
        text = "\n".join([f"line {i}" for i in range(20)])
        with patch.dict(os.environ, {"CHUNKING_MODE": "fixed"}):
            result = chunk_document(text, config=None)
        assert result["chunking_mode"] == "fixed"

    def test_config_fixed_mode(self):
        """chunk_document() with config={"chunking_mode": "fixed"} uses fixed mode."""
        text = "\n".join([f"line {i}" for i in range(60)])
        result = chunk_document(text, config={"chunking_mode": "fixed"})
        assert result["chunking_mode"] == "fixed"

    def test_config_fixed_with_custom_lines(self):
        """chunk_document() with config={"chunking_mode": "fixed", "fixed_chunk_lines": 10} uses 10-line chunks."""
        text = "\n".join([f"line {i}" for i in range(50)])
        result = chunk_document(text, config={"chunking_mode": "fixed", "fixed_chunk_lines": 10})
        assert result["chunking_mode"] == "fixed"
        assert result["chunk_count"] == 5
        # Verify each chunk has at most 10 lines
        for chunk in result["chunks"]:
            lines = chunk["content"].split("\n")
            assert len(lines) <= 10

    def test_config_fixed_uses_default_lines_when_not_specified(self):
        """chunk_document() with config={"chunking_mode": "fixed"} (no fixed_chunk_lines) uses FIXED_CHUNK_LINES."""
        text = "\n".join([f"line {i}" for i in range(100)])
        result = chunk_document(text, config={"chunking_mode": "fixed"})
        from chunking_worker.chunker import FIXED_CHUNK_LINES as default_lines
        first_chunk_lines = result["chunks"][0]["content"].split("\n")
        assert len(first_chunk_lines) == default_lines

    def test_config_overrides_env_var(self):
        """Per-rule config chunking_mode overrides the CHUNKING_MODE env var."""
        text = "\n".join([f"line {i}" for i in range(20)])
        # Env says llm, but config says fixed -- config should win
        with patch.dict(os.environ, {"CHUNKING_MODE": "llm"}):
            result = chunk_document(text, config={"chunking_mode": "fixed"})
        assert result["chunking_mode"] == "fixed"

    def test_unknown_mode_raises(self):
        """chunk_document() with an unknown chunking mode raises ValueError."""
        with pytest.raises(ValueError, match="Unknown chunking mode"):
            chunk_document("text", config={"chunking_mode": "unknown_mode"})

    def test_empty_config_falls_back_to_env(self):
        """chunk_document() with config={} (no chunking_mode key) falls back to env."""
        text = "\n".join([f"line {i}" for i in range(20)])
        with patch.dict(os.environ, {"CHUNKING_MODE": "fixed"}):
            result = chunk_document(text, config={})
        assert result["chunking_mode"] == "fixed"

    def test_config_fixed_small_document(self):
        """chunk_document() in fixed mode handles documents smaller than chunk_lines."""
        text = "line 1\nline 2\nline 3"
        result = chunk_document(text, config={"chunking_mode": "fixed", "fixed_chunk_lines": 100})
        assert result["chunk_count"] == 1
        assert result["chunks"][0]["content"] == text


class TestProviderResolution:
    """Tests for provider-specific LLM settings resolution."""

    def test_default_provider_is_openai_even_with_azure_or_custom_env(self):
        """OpenAI is now the default provider unless llm_provider is set explicitly."""
        with patch.dict(
            os.environ,
            {
                "OPENAI_API_KEY": "default-openai-key",
                "AZURE_OPENAI_API_KEY": "stale-azure-key",
                "AZURE_OPENAI_ENDPOINT": "https://azure.example.com",
                "OPENAI_API_BASE": "https://custom.example.com/v1",
            },
            clear=False,
        ):
            resolution = resolve_provider_settings({})

        assert resolution.provider == "openai"
        assert resolution.settings.OPENAI_API_KEY == "default-openai-key"
        assert resolution.settings.AZURE_OPENAI_ENDPOINT is None
        assert resolution.settings.OPENAI_API_BASE is None

    def test_azure_provider_requires_endpoint(self):
        """Explicit Azure provider should fail fast when the endpoint is missing."""
        with patch.dict(
            os.environ,
            {
                "AZURE_OPENAI_API_KEY": "azure-key",
                "AZURE_OPENAI_ENDPOINT": "",
                "OPENAI_API_KEY": "",
                "OPENAI_API_BASE": "",
            },
            clear=False,
        ):
            with pytest.raises(ValueError, match="AZURE_OPENAI_ENDPOINT"):
                resolve_provider_settings({"llm_provider": "azure"})

    def test_openai_provider_uses_named_api_key_env(self):
        """OpenAI provider uses llm_api_key_env and clears Azure/custom endpoints."""
        with patch.dict(
            os.environ,
            {
                "OPENAI_API_KEY": "default-openai-key",
                "CUSTOM_OPENAI_KEY": "named-openai-key",
                "AZURE_OPENAI_ENDPOINT": "https://azure.example.com",
                "OPENAI_API_BASE": "https://custom.example.com/v1",
                "MODEL_NAME": "base-model",
            },
            clear=False,
        ):
            resolution = resolve_provider_settings(
                {
                    "llm_provider": "openai",
                    "llm_model": "gpt-5-mini",
                    "llm_api_key_env": "CUSTOM_OPENAI_KEY",
                    "reasoning_effort": "low",
                    "temperature": 0.25,
                    "max_output_tokens": 4321,
                    "max_context_tokens": 9876,
                }
            )

        assert resolution.provider == "openai"
        assert resolution.skip_rate_limit is False
        assert resolution.settings.AZURE_OPENAI_ENDPOINT is None
        assert resolution.settings.OPENAI_API_BASE is None
        assert resolution.settings.OPENAI_API_KEY == "named-openai-key"
        assert resolution.settings.MODEL_NAME == "gpt-5-mini"
        assert resolution.settings.REASONING_EFFORT == "low"
        assert resolution.settings.TEMPERATURE == 0.25
        assert resolution.settings.MAX_OUTPUT_TOKENS == 4321
        assert resolution.settings.MAX_CONTEXT_TOKENS == 9876

    def test_openai_provider_supports_service_tier_override(self):
        """OpenAI provider should propagate service_tier into settings."""
        with patch.dict(
            os.environ,
            {
                "OPENAI_API_KEY": "default-openai-key",
                "AZURE_OPENAI_ENDPOINT": "",
                "OPENAI_API_BASE": "",
            },
            clear=False,
        ):
            resolution = resolve_provider_settings(
                {
                    "llm_provider": "openai",
                    "service_tier": "flex",
                }
            )

        assert resolution.provider == "openai"
        assert resolution.settings.SERVICE_TIER == "flex"

    def test_openai_provider_requires_named_api_key_env(self):
        """A named OpenAI key env var should not silently fall back to OPENAI_API_KEY."""
        with patch.dict(
            os.environ,
            {
                "OPENAI_API_KEY": "default-openai-key",
                "MISSING_OPENAI_KEY": "",
                "AZURE_OPENAI_ENDPOINT": "",
                "OPENAI_API_BASE": "",
            },
            clear=False,
        ):
            with pytest.raises(ValueError, match="MISSING_OPENAI_KEY"):
                resolve_provider_settings(
                    {
                        "llm_provider": "openai",
                        "llm_api_key_env": "MISSING_OPENAI_KEY",
                    }
                )

    def test_openai_provider_requires_default_api_key_when_no_named_env(self):
        """OpenAI provider should fail fast when no default API key is configured."""
        with patch.dict(
            os.environ,
            {
                "OPENAI_API_KEY": "",
                "AZURE_OPENAI_ENDPOINT": "",
                "OPENAI_API_BASE": "",
            },
            clear=False,
        ):
            with pytest.raises(ValueError, match="OPENAI_API_KEY"):
                resolve_provider_settings({"llm_provider": "openai"})

    def test_qwen_provider_keeps_dedicated_qwen_api_key(self):
        """Qwen provider uses QWEN_API_KEY rather than OPENAI_API_KEY."""
        with patch.dict(
            os.environ,
            {
                "OPENAI_API_KEY": "default-openai-key",
                "QWEN_API_KEY": "dedicated-qwen-key",
                "QWEN_API_BASE": "https://qwen.example.com/openai/v1",
            },
            clear=False,
        ):
            resolution = resolve_provider_settings({"llm_provider": "qwen"})

        assert resolution.provider == "qwen"
        assert resolution.skip_rate_limit is True
        assert resolution.settings.OPENAI_API_BASE == "https://qwen.example.com/openai/v1"
        assert resolution.settings.OPENAI_API_KEY == "dedicated-qwen-key"

    def test_rechunk_resolution_defaults_to_same_provider(self):
        """Recursive rechunking reuses the initial provider unless override is requested."""
        with patch.dict(os.environ, {"OPENAI_API_KEY": "default-key"}, clear=False):
            initial = resolve_provider_settings({"llm_provider": "openai", "llm_model": "gpt-5-mini"})
            rechunk = resolve_rechunk_provider_settings({}, default_resolution=initial)

        assert rechunk is initial

    def test_rechunk_resolution_uses_rechunk_model_env_for_same_provider(self):
        """RECHUNK_MODEL env var should override the rechunk model without changing provider."""
        with patch.dict(
            os.environ,
            {
                "OPENAI_API_KEY": "default-key",
                "RECHUNK_MODEL": "gpt-5.4-nano",
            },
            clear=False,
        ):
            initial = resolve_provider_settings({"llm_provider": "openai", "llm_model": "gpt-5-mini"})
            rechunk = resolve_rechunk_provider_settings({}, default_resolution=initial)

        assert rechunk is not initial
        assert rechunk.provider == "openai"
        assert rechunk.settings.MODEL_NAME == "gpt-5.4-nano"
        assert rechunk.settings.OPENAI_API_KEY == "default-key"

    def test_rechunk_resolution_override_uses_rechunk_fields(self):
        """Recursive rechunk override maps rechunk_* fields onto provider resolution."""
        with patch.dict(
            os.environ,
            {
                "OPENAI_API_KEY": "default-key",
                "ALT_OPENAI_KEY": "override-key",
            },
            clear=False,
        ):
            initial = resolve_provider_settings({"llm_provider": "openai", "llm_model": "gpt-5-mini"})
            rechunk = resolve_rechunk_provider_settings(
                {
                    "rechunk_llm_mode": "override",
                    "rechunk_llm_provider": "custom",
                    "rechunk_llm_model": "gpt-5-nano",
                    "rechunk_llm_endpoint": "https://example.com/v1",
                    "rechunk_llm_api_key_env": "ALT_OPENAI_KEY",
                },
                default_resolution=initial,
            )

        assert rechunk.provider == "custom"
        assert rechunk.settings.OPENAI_API_BASE == "https://example.com/v1"
        assert rechunk.settings.OPENAI_API_KEY == "override-key"
        assert rechunk.settings.MODEL_NAME == "gpt-5-nano"

    def test_rechunk_resolution_override_uses_rechunk_model_env_as_fallback(self):
        """Override mode should honor RECHUNK_MODEL when rechunk_llm_model is omitted."""
        with patch.dict(
            os.environ,
            {
                "OPENAI_API_KEY": "default-key",
                "RECHUNK_MODEL": "gpt-5.4-nano",
            },
            clear=False,
        ):
            initial = resolve_provider_settings({"llm_provider": "openai", "llm_model": "gpt-5-mini"})
            rechunk = resolve_rechunk_provider_settings(
                {
                    "rechunk_llm_mode": "override",
                    "rechunk_llm_provider": "openai",
                },
                default_resolution=initial,
            )

        assert rechunk.provider == "openai"
        assert rechunk.settings.MODEL_NAME == "gpt-5.4-nano"

    def test_rechunk_resolution_override_uses_rechunk_service_tier(self):
        """Override mode should map rechunk_llm_service_tier onto provider settings."""
        with patch.dict(os.environ, {"OPENAI_API_KEY": "default-key"}, clear=False):
            initial = resolve_provider_settings({"llm_provider": "openai", "llm_model": "gpt-5-mini"})
            rechunk = resolve_rechunk_provider_settings(
                {
                    "rechunk_llm_mode": "override",
                    "rechunk_llm_provider": "openai",
                    "rechunk_llm_service_tier": "flex",
                },
                default_resolution=initial,
            )

        assert rechunk.provider == "openai"
        assert rechunk.settings.SERVICE_TIER == "flex"


# ---------------------------------------------------------------------------
# Integration: end-to-end custom config through executor
# ---------------------------------------------------------------------------


class TestEndToEndCustomConfig:
    """Integration tests that exercise the full custom config flow."""

    def test_custom_type_flows_through_executor(self):
        """Custom chunk type via build_models() flows through executor correctly."""
        custom_types = [{"name": "ANNEX", "description": "Annex"}]
        ct_enum, pp_enum = extend_enums(custom_chunk_types=custom_types)
        Template, *_ = build_models(ct_enum, pp_enum)

        template = Template.model_validate({
            "chunks": [
                {"method": "line_range", "start": 1, "end": 3, "chunk_type": "ANNEX"},
            ]
        })
        text = "Annex A\nContent line 1\nContent line 2"
        executor = ChunkingExecutor(template)
        chunks = executor.execute(text)
        assert len(chunks) == 1
        assert chunks[0].chunk_type == "ANNEX"

    def test_default_chunk_types_flow_through_executor(self):
        """Default chunk type (REST) works through executor using standard ChunkingTemplate."""
        template = ChunkingTemplate.model_validate({
            "chunks": [
                {"method": "line_range", "start": 1, "end": 3, "chunk_type": "REST"},
                {"method": "line_range", "start": 4, "end": None},
            ]
        })
        text = "Title\nParty A\nParty B\n1. First clause\n2. Second clause"
        executor = ChunkingExecutor(template)
        chunks = executor.execute(text)
        assert len(chunks) == 2
        assert chunks[0].chunk_type == "REST"
        assert chunks[1].chunk_type is None

    def test_custom_preset_flows_through_executor(self):
        """Custom preset via build_models() flows through executor correctly."""
        custom_presets = [
            {"name": "EQUALS_LINE", "description": "Split on === lines", "regex": r"^={3,}$"},
        ]
        ct_enum, pp_enum = extend_enums(custom_presets=custom_presets)
        Template, *_ = build_models(ct_enum, pp_enum)
        merged_registry = build_merged_pattern_registry(custom_presets)

        template = Template.model_validate({
            "chunks": [
                {"method": "predefined_split", "pattern_name": "EQUALS_LINE"},
            ]
        })
        text = "First section\n===\nSecond section\n===\nThird section"
        executor = ChunkingExecutor(template, pattern_registry=merged_registry)
        chunks = executor.execute(text)
        assert len(chunks) >= 2

    def test_custom_registry_override_flows_through_executor(self):
        """Custom pattern_registry (overriding a default preset) works through executor."""
        # Override BLANK_LINE preset to match === lines instead
        custom_presets = [
            {"name": "BLANK_LINE", "description": "overridden to match ===", "regex": r"^={3,}$"},
        ]
        merged_registry = build_merged_pattern_registry(custom_presets)

        template = ChunkingTemplate.model_validate({
            "chunks": [
                {"method": "predefined_split", "pattern_name": "BLANK_LINE"},
            ]
        })
        text = "First section\n===\nSecond section\n===\nThird section"
        executor = ChunkingExecutor(template, pattern_registry=merged_registry)
        chunks = executor.execute(text)
        assert len(chunks) >= 2

    def test_custom_preset_through_validator(self):
        """Full flow: custom preset via build_models() through validator and executor."""
        custom_presets = [
            {"name": "STAR_LINE", "description": "Split on *** lines", "regex": r"^\*{3,}$"},
        ]
        ct_enum, pp_enum = extend_enums(custom_presets=custom_presets)
        Template, *_ = build_models(ct_enum, pp_enum)
        merged_registry = build_merged_pattern_registry(custom_presets)

        template = Template.model_validate({
            "chunks": [
                {"method": "predefined_split", "pattern_name": "STAR_LINE"},
            ]
        })
        lines = ["Header text"]
        for i in range(1, 3):
            lines.append("***")
            lines.extend([f"Clause {i} body line {j}" for j in range(10)])
        text = "\n".join(lines)

        v = Validator(pattern_registry=merged_registry)
        result = v.validate(template, text)
        assert not any(e.rule_name == "execution_failed" for e in result.errors)

    def test_custom_registry_through_validator(self):
        """Full flow: custom registry override -> validator -> executor, all passing."""
        # Override BULLET_DOT preset to match *** lines
        custom_presets = [
            {"name": "BULLET_DOT", "description": "overridden", "regex": r"^\*{3,}$"},
        ]
        merged_registry = build_merged_pattern_registry(custom_presets)

        template = ChunkingTemplate.model_validate({
            "chunks": [
                {"method": "predefined_split", "pattern_name": "BULLET_DOT"},
            ]
        })
        lines = ["Header text"]
        for i in range(1, 3):
            lines.append("***")
            lines.extend([f"Clause {i} body line {j}" for j in range(10)])
        text = "\n".join(lines)

        v = Validator(pattern_registry=merged_registry)
        result = v.validate(template, text)
        assert not any(e.rule_name == "execution_failed" for e in result.errors)
