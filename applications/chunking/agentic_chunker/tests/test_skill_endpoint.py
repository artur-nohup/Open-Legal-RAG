"""Tests for the Azure AI Search custom Web API skill endpoint.

Validates that the /api/chunk endpoint conforms to the Azure AI Search
custom skill interface:
  - Request envelope: { "values": [{ "recordId": "...", "data": { ... } }] }
  - Response envelope: { "values": [{ "recordId": "...", "data": { ... }, "errors": ..., "warnings": ... }] }
  - 1:1 record mapping (one response record per input record)
  - Chunks returned as an array inside ``data``

Uses a user-provided template so these tests run without an LLM client.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from agentic_chunker.api.app import app


SAMPLE_DOCUMENT = """\
CONFIDENTIALITY AGREEMENT

This Agreement is entered into as of January 1, 2024.

1. Definitions
For purposes of this Agreement, "Confidential Information" means
any non-public information disclosed by either party.

2. Obligations
The Receiving Party shall hold and maintain the Confidential
Information in strict confidence.

3. Term
This Agreement shall remain in effect for a period of two (2) years
from the date of execution.

4. Governing Law
This Agreement shall be governed by and construed in accordance
with the laws of the State of Delaware.
"""

# A simple template that splits by numbered clauses
TEMPLATE = {
    "chunks": [
        {
            "method": "regex_split",
            "pattern": r"^\d+\.\s",
        }
    ]
}


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


class TestSkillEndpointSchema:
    """Verify the response conforms to the Azure AI Search skill interface."""

    def test_single_record_with_template(self, client: TestClient):
        """Single record with an explicit template produces correct envelope."""
        payload = {
            "values": [
                {
                    "recordId": "rec-001",
                    "data": {
                        "text": SAMPLE_DOCUMENT,
                        "template": TEMPLATE,
                    },
                }
            ]
        }

        resp = client.post("/api/chunk", json=payload)
        assert resp.status_code == 200

        body = resp.json()

        # Top-level must have "values"
        assert "values" in body
        assert isinstance(body["values"], list)

        # Exactly one response record
        assert len(body["values"]) == 1

        record = body["values"][0]

        # recordId must match
        assert record["recordId"] == "rec-001"

        # data must be present
        assert "data" in record
        data = record["data"]

        # chunks must be a list
        assert "chunks" in data
        assert isinstance(data["chunks"], list)
        assert len(data["chunks"]) > 0

        # Each chunk has the expected fields
        for chunk in data["chunks"]:
            assert "content" in chunk
            assert "start_line" in chunk
            assert "end_line" in chunk
            assert "depth" in chunk
            assert "hierarchy_path" in chunk
            assert "rule_type" in chunk
            assert "pattern_used" in chunk
            assert "breadcrumb" in chunk
            assert "heading_line_count" in chunk

        # Metadata
        assert data["total_chunks"] == len(data["chunks"])
        assert data["doc_id"] is not None

        # errors and warnings must be present (can be null)
        assert "errors" in record
        assert "warnings" in record

    def test_multiple_records(self, client: TestClient):
        """Batch of records returns exactly one response per input, matched by recordId."""
        payload = {
            "values": [
                {
                    "recordId": "alpha",
                    "data": {
                        "text": "Line one\nLine two\nLine three",
                        "template": {
                            "chunks": [
                                {"method": "predefined_split", "pattern_name": "BLANK_LINE"}
                            ]
                        },
                    },
                },
                {
                    "recordId": "beta",
                    "data": {
                        "text": SAMPLE_DOCUMENT,
                        "template": TEMPLATE,
                    },
                },
            ]
        }

        resp = client.post("/api/chunk", json=payload)
        assert resp.status_code == 200

        body = resp.json()
        assert len(body["values"]) == 2

        returned_ids = {r["recordId"] for r in body["values"]}
        assert returned_ids == {"alpha", "beta"}

    def test_record_with_error_still_returns_envelope(self, client: TestClient):
        """A record that fails still gets a proper response record with errors."""
        payload = {
            "values": [
                {
                    "recordId": "bad-template",
                    "data": {
                        "text": "Some text here.",
                        "template": {"chunks": [{"method": "regex_split", "pattern": "(unclosed["}]},
                    },
                }
            ]
        }

        resp = client.post("/api/chunk", json=payload)
        assert resp.status_code == 200

        body = resp.json()
        assert len(body["values"]) == 1

        record = body["values"][0]
        assert record["recordId"] == "bad-template"

        # Should have errors
        assert record["errors"] is not None
        assert len(record["errors"]) > 0
        assert "message" in record["errors"][0]

    def test_empty_values_returns_empty(self, client: TestClient):
        """Empty values array returns empty values array."""
        payload = {"values": []}

        resp = client.post("/api/chunk", json=payload)
        assert resp.status_code == 200

        body = resp.json()
        assert body["values"] == []

    def test_chunks_contain_document_content(self, client: TestClient):
        """Verify chunks actually contain parts of the original document."""
        payload = {
            "values": [
                {
                    "recordId": "content-check",
                    "data": {
                        "text": SAMPLE_DOCUMENT,
                        "template": TEMPLATE,
                    },
                }
            ]
        }

        resp = client.post("/api/chunk", json=payload)
        body = resp.json()
        record = body["values"][0]
        chunks = record["data"]["chunks"]

        # Should find the numbered sections
        all_content = " ".join(c["content"] for c in chunks)
        assert "Definitions" in all_content
        assert "Obligations" in all_content
        assert "Governing Law" in all_content

    def test_line_range_heading_lines_are_returned_in_response(self, client: TestClient):
        """Manual line_range chunks can carry heading metadata in the API response."""
        payload = {
            "values": [
                {
                    "recordId": "heading-lines",
                    "data": {
                        "text": "Manual Heading\nBody line one\nBody line two",
                        "template": {
                            "chunks": [
                                {
                                    "method": "line_range",
                                    "start": 1,
                                    "end": 3,
                                    "heading_lines": 1,
                                    "chunk_type": "REST",
                                }
                            ]
                        },
                    },
                }
            ]
        }

        resp = client.post("/api/chunk", json=payload)
        assert resp.status_code == 200

        chunk = resp.json()["values"][0]["data"]["chunks"][0]
        assert chunk["content"] == "Manual Heading\nBody line one\nBody line two"
        assert chunk["heading_line_count"] == 1
        assert chunk["breadcrumb"] == []


class TestHealthEndpoint:
    """Verify the health endpoint still works."""

    def test_health(self, client: TestClient):
        resp = client.get("/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "healthy"
        assert "total_documents" in body
        assert "learned_patterns" in body
