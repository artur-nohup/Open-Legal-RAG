import assert from "node:assert/strict";
import test from "node:test";

import { getChunkNavigation } from "../src/lib/chunk-utils";
import type { ChunkerDocument, ChunkOutput } from "../src/lib/types";

function makeChunk(
  overrides: Partial<ChunkOutput> & Pick<ChunkOutput, "hierarchy_path" | "content">
): ChunkOutput {
  const { hierarchy_path, content, ...rest } = overrides;
  return {
    content,
    start_line: 0,
    end_line: 0,
    depth: hierarchy_path.split(".").length,
    hierarchy_path,
    chunk_type: "paragraph",
    heading_line_count: 0,
    is_synthetic: false,
    content_source: "stored",
    ...rest,
  };
}

test("synthetic parents fall back to child text when original text is unavailable", () => {
  const doc: ChunkerDocument = {
    doc_id: "doc-1",
    index_name: "test-index",
    total_chunks: 2,
    chunks: [
      makeChunk({
        hierarchy_path: "1.0.1",
        content: "First child text",
      }),
      makeChunk({
        hierarchy_path: "1.0.2",
        content: "Second child text",
      }),
    ],
  };

  const navigation = getChunkNavigation(doc, "1.0", "Synthetic parent doc", "test-index");
  assert.ok(navigation);
  assert.equal(navigation.current.is_synthetic, true);
  assert.equal(
    navigation.current.content,
    "First child text\n\nSecond child text"
  );
  assert.equal(navigation.current.content_source, "reconstructed");
});

test("synthetic parents prefer each child's best available text without duplicating grandchildren", () => {
  const doc: ChunkerDocument = {
    doc_id: "doc-2",
    index_name: "test-index",
    total_chunks: 2,
    chunks: [
      makeChunk({
        hierarchy_path: "2.0",
        content: "Parent chunk text",
        chunk_type: "section",
      }),
      makeChunk({
        hierarchy_path: "2.0.1",
        content: "Nested child text",
      }),
    ],
  };

  const navigation = getChunkNavigation(doc, "2", "Mixed doc", "test-index");
  assert.ok(navigation);
  assert.equal(navigation.current.is_synthetic, true);
  assert.equal(navigation.current.content, "Parent chunk text");
});
