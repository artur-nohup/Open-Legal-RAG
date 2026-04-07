import assert from "node:assert/strict";
import test from "node:test";

import {
  exclusionInternals,
  markSearchExclusionSchema,
} from "../src/tools/mark-search-exclusion.js";

test("search exclusion requires explicit user direction", () => {
  assert.throws(
    () =>
      markSearchExclusionSchema.parse({
        scope: "document",
        doc_id: "doc-1",
        reason_kind: "low_quality",
        reason: "The whole document is junk",
        source_index: "contracts-v1",
      }),
    /explicit user direction/
  );
});

test("chunk exclusion requires chunk_index", () => {
  assert.throws(
    () =>
      markSearchExclusionSchema.parse({
        scope: "chunk",
        doc_id: "doc-1",
        reason_kind: "irrelevant",
        reason: "This clause should not be searchable",
        user_directed: true,
        source_index: "contracts-v1",
      }),
    /chunk_index is required/
  );
});

test("search exclusion requires source_index", () => {
  assert.throws(
    () =>
      markSearchExclusionSchema.parse({
        scope: "document",
        doc_id: "doc-1",
        reason_kind: "low_quality",
        reason: "Exclude this from one index only",
        user_directed: true,
      }),
    /source_index is required/
  );
});

test("payload normalizes optional fields for a document exclusion", () => {
  const parsed = markSearchExclusionSchema.parse({
    scope: "document",
    doc_id: "doc-42",
    reason_kind: "low_quality",
    reason: "  User said this whole document is low quality  ",
    user_directed: true,
    query_text: "  find warranty clauses  ",
    source_index: "  nda_docs  ",
    metadata: {
      filename: "nda.pdf",
    },
  });

  assert.deepEqual(exclusionInternals.buildPayload(parsed), {
    row_key: "doc-42",
    scope: "document",
    reason_kind: "low_quality",
    reason: "User said this whole document is low quality",
    user_directed: true,
    chunk_index: null,
    hierarchy_path_snapshot: null,
    query_text: "find warranty clauses",
    source_index: "nda_docs",
    metadata: {
      filename: "nda.pdf",
    },
  });
});

test("chunk exclusion preserves the targeted chunk index", () => {
  const parsed = markSearchExclusionSchema.parse({
    scope: "chunk",
    doc_id: "doc-5",
    chunk_index: 7,
    hierarchy_path_snapshot: "1.2.3",
    reason_kind: "irrelevant",
    reason: "User said this clause is irrelevant",
    user_directed: true,
    source_index: "contracts-v1",
  });

  assert.equal(parsed.chunk_index, 7);
  assert.equal(parsed.user_directed, true);
});
