import assert from "node:assert/strict";
import test from "node:test";

import { parseQuery } from "../src/query-parser.js";
import { executeSearch } from "../src/query-executor.js";
import { search } from "../src/tools/search.js";
import { discoverIndex } from "../src/tools/discover-index.js";

test("executeSearch does not expose dossier_name in search hits", async () => {
  const client = {
    search: async () => ({
      hits: {
        hits: [
          {
            _id: "doc-1_0",
            _score: 1,
            _source: {
              row_key: "doc-1",
              content: "Clause text",
              chunk_type: "CLAUSE",
              hierarchy_path: "1.0.1",
              breadcrumb: ["Heading"],
              chunk_index: 0,
              filename: "test.docx",
              dossier_name: "Sensitive dossier",
              document_language: "ENGLISH",
            },
          },
        ],
        total: { value: 1 },
      },
    }),
    indices: {
      getMapping: async () => ({
        "test-index": {
          mappings: {
            properties: {
              content_vector: { dims: 2 },
            },
          },
        },
      }),
    },
  };

  const result = await executeSearch(
    client as never,
    "test-index",
    parseQuery("K:(clause)"),
    undefined,
    10,
    undefined
  );

  assert.equal(result.results.length, 1);
  assert.equal("dossier_name" in result.results[0]!, false);
});

test("search rejects dossier-based filters", async () => {
  await assert.rejects(
    search({} as never, {
      index: "test-index",
      query: "confidentiality",
      filters: {
        dossier_name: ["Sensitive dossier"],
      },
      size: 10,
    }),
    /Filter 'dossier_name' is not available through the search MCP/i
  );
});

test("discoverIndex hides dossier fields from schema output", async () => {
  const client = {
    indices: {
      getMapping: async () => ({
        "test-index": {
          mappings: {
            properties: {
              filename: { type: "keyword" },
              dossier_name: { type: "keyword" },
              dossier_id: { type: "keyword" },
              document_language: { type: "keyword" },
            },
          },
        },
      }),
    },
    search: async () => ({
      aggregations: {
        card_filename: { value: 1 },
        card_document_language: { value: 1 },
        terms_filename: { buckets: [{ key: "test.docx", doc_count: 1 }] },
        terms_document_language: { buckets: [{ key: "ENGLISH", doc_count: 1 }] },
      },
    }),
  };

  const result = await discoverIndex(client as never, {
    action: "describe",
    index: "test-index",
  });

  const first = result.content[0];
  assert.equal(first?.type, "text");
  if (first?.type !== "text") {
    throw new Error("Expected text result");
  }

  const parsed = JSON.parse(first.text) as {
    fields: Array<{ field: string }>;
  };
  assert.deepEqual(
    parsed.fields.map((field) => field.field).sort(),
    ["document_language", "filename"]
  );
});
