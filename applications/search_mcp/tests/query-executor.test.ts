import assert from "node:assert/strict";
import test from "node:test";

import { parseQuery } from "../src/query-parser.js";
import { executeSearch, searchInternals } from "../src/query-executor.js";

const ALL_KEYWORD_FIELDS = [
  "content^1",
  "content_with_context^0.5",
  "content_en^1.15",
  "content_with_context_en^0.575",
  "content_de^1.15",
  "content_with_context_de^0.575",
];
const GERMAN_KEYWORD_FIELDS = [
  "content^1",
  "content_with_context^0.5",
  "content_de^1.15",
  "content_with_context_de^0.575",
];
const OTHER_KEYWORD_FIELDS = [
  "content^1",
  "content_with_context^0.5",
];

function makeClient(vectorDims: number = 2) {
  const calls: any[] = [];

  return {
    calls,
    client: {
      search: async (request: any) => {
        calls.push(request);
        return {
          hits: {
            hits: [],
            total: { value: 0 },
          },
        };
      },
      indices: {
        getMapping: async () => ({
          "test-index": {
            mappings: {
              properties: {
                content_vector: { dims: vectorDims },
              },
            },
          },
        }),
      },
    },
  };
}

test("keyword search uses the multilingual keyword field set", async () => {
  const { client, calls } = makeClient();

  await executeSearch(
    client as any,
    "test-index",
    parseQuery("K:(termination AND notice)"),
    undefined,
    10,
    undefined
  );

  assert.equal(calls.length, 1);
  assert.deepEqual(
    calls[0].retriever.standard.query.query_string.fields,
    ALL_KEYWORD_FIELDS
  );
  assert.equal(
    calls[0].retriever.standard.query.query_string.query,
    "termination AND notice"
  );
});

test("hybrid search builds weighted RRF retrievers and exact language filters", async (t) => {
  t.mock.method(searchInternals, "embedQuery", async () => [0.1, 0.2]);

  const { client, calls } = makeClient();

  await executeSearch(
    client as any,
    "test-index",
    parseQuery("3*K:(termination) S:(end of agreement)"),
    { document_language: ["ENGLISH_GERMAN_MIXED", "OTHER"] },
    10,
    undefined
  );

  const request = calls[0];
  assert.equal(request.retriever.rrf.retrievers[0].weight, 3);
  assert.equal(request.retriever.rrf.retrievers[1].weight, 1);
  assert.deepEqual(
    request.retriever.rrf.retrievers[0].retriever.standard.query.query_string.fields,
    ALL_KEYWORD_FIELDS
  );
  assert.deepEqual(
    request.retriever.rrf.retrievers[0].retriever.standard.filter.bool.filter,
    [{ terms: { document_language: ["ENGLISH_GERMAN_MIXED", "OTHER"] } }]
  );
  assert.deepEqual(
    request.retriever.rrf.retrievers[1].retriever.knn.filter.bool.filter,
    [{ terms: { document_language: ["ENGLISH_GERMAN_MIXED", "OTHER"] } }]
  );
});

test("semantic-only search fails cleanly on vector dimension mismatch", async (t) => {
  t.mock.method(searchInternals, "embedQuery", async () => [0.1, 0.2, 0.3]);

  const { client } = makeClient(2);

  await assert.rejects(
    executeSearch(
      client as any,
      "test-index",
      parseQuery("S:(payment obligations)"),
      undefined,
      10,
      undefined
    ),
    /Semantic search is not available/
  );
});

test("keyword search routes to german-analyzed fields when filtered to german", async () => {
  const { client, calls } = makeClient();

  await executeSearch(
    client as any,
    "test-index",
    parseQuery("K:(gewährleistung)"),
    { document_language: ["GERMAN"] },
    10,
    undefined
  );

  assert.deepEqual(
    calls[0].retriever.standard.query.query_string.fields,
    GERMAN_KEYWORD_FIELDS
  );
});

test("keyword search routes to standard fields only when filtered to other", async () => {
  const { client, calls } = makeClient();

  await executeSearch(
    client as any,
    "test-index",
    parseQuery("K:(contract)"),
    { document_language: ["OTHER"] },
    10,
    undefined
  );

  assert.deepEqual(
    calls[0].retriever.standard.query.query_string.fields,
    OTHER_KEYWORD_FIELDS
  );
});

test("search results fall back to the chunk heading when stored breadcrumb is empty", async () => {
  const hitClient = {
    search: async () => ({
      hits: {
        hits: [
          {
            _id: "doc-1_7",
            _score: 1,
            _source: {
              row_key: "doc-1",
              content: "Clause 10.2.15 Environment\nBody text",
              chunk_type: "CLAUSE",
              hierarchy_path: "1.0.2.0.15.0.1",
              breadcrumb: [],
              chunk_index: 7,
              heading_line_count: 1,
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
    hitClient as any,
    "test-index",
    parseQuery("K:(environment)"),
    undefined,
    10,
    undefined
  );

  assert.deepEqual(result.results[0]?.breadcrumb, ["Clause 10.2.15 Environment"]);
});
