import { z } from "zod";
import type { Client } from "@elastic/elasticsearch";
import { parseQuery } from "../query-parser.js";
import { executeSearch, type ActiveFilters } from "../query-executor.js";
import { isProtectedMetadataField, listProtectedMetadataFields } from "../protected-fields.js";

const DEFAULT_INDEX = process.env.ES_INDEX_NAME || "nda_documents_hq_d1536";

export const searchDescription =
  "Search documents using the unified query DSL. Supports keyword search K:(...), semantic search S:(...), weighted hybrid (e.g. '3*K:(term) S:(concept)'), or plain text (auto-hybrid). Apply filters by field name.";

export const searchSchema = z.object({
  index: z.string().default(DEFAULT_INDEX).describe("Elasticsearch index to search"),
  query: z
    .string()
    .describe(
      "Query DSL string. Plain text = hybrid. K:(ES query_string) = keyword. S:(natural language) = semantic. Prefix with weight: 3*K:(...). Combine freely."
    ),
  filters: z
    .record(z.any())
    .optional()
    .describe(
      "Filters: { field: string[] } for terms, { field: {min,max} } for numeric range, { field: {from,to} } for date range, { field: boolean } for toggle"
    ),
  size: z.number().int().min(1).max(100).default(10).describe("Results per page (1-100)"),
  search_after: z.string().optional().describe("Base64 pagination cursor from previous response"),
});

type Args = z.infer<typeof searchSchema>;

export async function search(client: Client, args: Args) {
  const parsed = parseQuery(args.query);
  const filters = args.filters as ActiveFilters | undefined;

  const protectedField = Object.keys(filters ?? {}).find(isProtectedMetadataField);
  if (protectedField) {
    throw new Error(
      `Filter '${protectedField}' is not available through the search MCP. Hidden fields: ${listProtectedMetadataFields().join(", ")}`
    );
  }

  const response = await executeSearch(
    client,
    args.index,
    parsed,
    filters,
    args.size,
    args.search_after
  );

  // Format results compactly for agent consumption
  const formatted = response.results.map((r) => ({
    doc_id: r.doc_id,
    chunk_type: r.chunk_type,
    hierarchy_path: r.hierarchy_path,
    breadcrumb: r.breadcrumb,
    chunk_index: r.chunk_index,
    filename: r.filename,
    document_language: r.document_language,
    score: Math.round(r.score * 10000) / 10000,
    highlights: r.highlights,
    content: r.content,
  }));

  const output = {
    query_parsed: {
      has_keyword: parsed.totalKeywordWeight > 0,
      has_semantic: parsed.totalSemanticWeight > 0,
      keyword_weight: parsed.totalKeywordWeight,
      semantic_weight: parsed.totalSemanticWeight,
    },
    total_count: response.total_count,
    cursor: response.cursor,
    results: formatted,
  };

  return {
    content: [{ type: "text" as const, text: JSON.stringify(output, null, 2) }],
  };
}
