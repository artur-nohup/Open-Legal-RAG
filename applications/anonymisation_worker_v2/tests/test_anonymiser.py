from __future__ import annotations

import re
from types import SimpleNamespace

from anonymisation_worker_v2 import anonymiser


def _runtime() -> SimpleNamespace:
    return SimpleNamespace(
        client=None,
        provider="azure",
        model_name="test-model",
        reasoning_effort=None,
        skip_rate_limit=False,
    )


def _main_text(chunk_text_with_context: str) -> str:
    text = re.sub(
        r"\[CONTEXT_BEFORE\].*?\[/CONTEXT_BEFORE\]\s*",
        "",
        chunk_text_with_context,
        flags=re.DOTALL,
    )
    return re.sub(
        r"\s*\[CONTEXT_AFTER\].*?\[/CONTEXT_AFTER\]",
        "",
        text,
        flags=re.DOTALL,
    )


def test_whitespace_trim_preserves_surrounding_spaces(monkeypatch) -> None:
    def fake_extract_entities(**kwargs):
        return ([{"text": " BAR ", "type": "COMPANY", "cipher": "COMPANY_A"}], 0, 0)

    monkeypatch.setattr(anonymiser, "extract_entities", fake_extract_entities)

    output = anonymiser.anonymise_document(
        runtime=_runtime(),
        chunks=[{"chunk_index": 0, "chunk_type": "BODY", "content": "foo BAR baz"}],
        config=None,
    )

    assert output["anonymised_chunks"][0]["content"] == "foo COMPANY_A baz"


def test_document_cipher_mode_keeps_stable_labels_and_final_sweep(monkeypatch) -> None:
    def fake_extract_entities(**kwargs):
        main_text = _main_text(kwargs["chunk_text_with_context"])
        if main_text.startswith("Later"):
            return ([{"text": "Acme GmbH", "type": "COMPANY", "cipher": "COMPANY_A"}], 3, 1)
        return ([], 0, 0)

    monkeypatch.setattr(anonymiser, "extract_entities", fake_extract_entities)

    output = anonymiser.anonymise_document(
        runtime=_runtime(),
        chunks=[
            {"chunk_index": 0, "chunk_type": "BODY", "content": "Intro Acme GmbH"},
            {"chunk_index": 1, "chunk_type": "BODY", "content": "Later Acme GmbH"},
        ],
        config={"mode": "document_ciphers"},
    )

    assert output["anonymised_chunks"][0]["content"] == "Intro COMPANY_A"
    assert output["anonymised_chunks"][1]["content"] == "Later COMPANY_A"
    assert output["cipher_map"] == {"COMPANY_A": ["Acme GmbH", "Acme"]}
    assert output["model"] == "test-model"


def test_parallel_generic_mode_uses_generic_labels_and_preserves_order(monkeypatch) -> None:
    def fake_extract_entities(**kwargs):
        main_text = _main_text(kwargs["chunk_text_with_context"])
        if main_text == "Chunk one: Acme GmbH":
            return ([{"text": "Acme GmbH", "type": "COMPANY", "cipher": "COMPANY_A"}], 7, 2)
        if main_text == "Chunk two: Bob":
            return ([{"text": "Bob", "type": "PERSON", "cipher": "PERSON_A"}], 5, 1)
        return ([], 0, 0)

    monkeypatch.setattr(anonymiser, "extract_entities", fake_extract_entities)

    output = anonymiser.anonymise_document(
        runtime=_runtime(),
        chunks=[
            {"chunk_index": 0, "chunk_type": "BODY", "content": "Chunk one: Acme GmbH"},
            {"chunk_index": 1, "chunk_type": "BODY", "content": "Chunk two: Bob"},
        ],
        config={"mode": "parallel_generic", "parallel_workers": 2},
    )

    assert [chunk["content"] for chunk in output["anonymised_chunks"]] == [
        "Chunk one: COMPANY",
        "Chunk two: PERSON",
    ]
    assert output["cipher_map"] == {
        "COMPANY": ["Acme GmbH", "Acme"],
        "PERSON": ["Bob"],
    }
    assert output["processed_chunk_count"] == 2


def test_parallel_generic_mode_does_not_leak_mappings_between_chunks(monkeypatch) -> None:
    def fake_extract_entities(**kwargs):
        main_text = _main_text(kwargs["chunk_text_with_context"])
        if main_text == "Chunk one: Acme GmbH":
            return ([{"text": "Acme GmbH", "type": "COMPANY", "cipher": "COMPANY_A"}], 0, 0)
        return ([], 0, 0)

    monkeypatch.setattr(anonymiser, "extract_entities", fake_extract_entities)

    output = anonymiser.anonymise_document(
        runtime=_runtime(),
        chunks=[
            {"chunk_index": 0, "chunk_type": "BODY", "content": "Chunk one: Acme GmbH"},
            {"chunk_index": 1, "chunk_type": "BODY", "content": "Chunk two: Acme GmbH"},
        ],
        config={"mode": "parallel_generic", "parallel_workers": 2},
    )

    assert output["anonymised_chunks"][0]["content"] == "Chunk one: COMPANY"
    assert output["anonymised_chunks"][1]["content"] == "Chunk two: Acme GmbH"
