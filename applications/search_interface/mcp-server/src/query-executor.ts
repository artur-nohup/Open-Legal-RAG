import type { Client } from "@elastic/elasticsearch";
import type { ParsedQuery } from "./query-parser.js";
import { embedQuery } from "./embedding-client.js";

export const searchInternals = {
  embedQuery,
};

type FilterValue =
  | string[]
  | { min?: number; max?: number }
  | { from?: string; to?: string }
  | boolean;

export type ActiveFilters = Record<string, FilterValue>;

export interface SearchHit {
  id: string;
  content: string;
  score: number;
  highlights: string[];
  doc_id: string;
  chunk_type: string | null;
  hierarchy_path: string;
  breadcrumb: string[];
  chunk_index: number;
  heading_line_count: number;
  filename: string | undefined;
  dossier_name: string | undefined;
  document_language: string | undefined;
}

export interface SearchResponse {
  results: SearchHit[];
  total_count: number;
  cursor: string | null;
}

interface PaginationCursor {
  from: number;
}

const VECTOR_FIELD = "content_vector";
const BASE_KEYWORD_FIELDS = [
  "content^1",
  "content_with_context^0.5",
];
const ENGLISH_KEYWORD_FIELDS = [
  "content_en^1.15",
  "content_with_context_en^0.575",
];
const GERMAN_KEYWORD_FIELDS = [
  "content_de^1.15",
  "content_with_context_de^0.575",
];
const DEFAULT_RANK_WINDOW_SIZE = 50;
const DEFAULT_NUM_CANDIDATES = 150;
const MAX_NUM_CANDIDATES = 10_000;
const indexVectorDimsCache = new Map<string, number | null>();

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export function buildFilterClauses(filters: ActiveFilters): any[] {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const clauses: any[] = [];

  for (const [field, value] of Object.entries(filters)) {
    if (value === undefined || value === null) continue;

    if (Array.isArray(value)) {
      if (value.length > 0) {
        clauses.push({ terms: { [field]: value } });
      }
    } else if (typeof value === "boolean") {
      clauses.push({ term: { [field]: value } });
    } else if (typeof value === "object") {
      const obj = value as Record<string, unknown>;
      if ("from" in obj || "to" in obj) {
        const range: Record<string, unknown> = {};
        if (obj.from !== undefined) range.gte = obj.from;
        if (obj.to !== undefined) range.lte = obj.to;
        if (Object.keys(range).length > 0) {
          clauses.push({ range: { [field]: range } });
        }
      } else if ("min" in obj || "max" in obj) {
        const range: Record<string, unknown> = {};
        if (obj.min !== undefined) range.gte = obj.min;
        if (obj.max !== undefined) range.lte = obj.max;
        if (Object.keys(range).length > 0) {
          clauses.push({ range: { [field]: range } });
        }
      }
    }
  }

  return clauses;
}

function decodeCursor(cursor: string | undefined): PaginationCursor | null {
  if (!cursor) return null;
  try {
    return JSON.parse(Buffer.from(cursor, "base64").toString("utf-8")) as PaginationCursor;
  } catch {
    return null;
  }
}

function encodeCursor(from: number): string {
  return Buffer.from(JSON.stringify({ from })).toString("base64");
}

function extractHeadingLabel(source: Record<string, unknown>): string {
  const content = String(source.content ?? "").trim();
  if (!content) return "";

  const headingLineCount = Number(source.heading_line_count ?? 0);
  const lines = content
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);

  if (lines.length === 0) return "";
  if (headingLineCount > 0) {
    return lines.slice(0, headingLineCount).join(" ");
  }
  return lines[0];
}

function resolveBreadcrumb(source: Record<string, unknown>): string[] {
  const breadcrumb = Array.isArray(source.breadcrumb)
    ? source.breadcrumb
        .map((item) => String(item).trim())
        .filter(Boolean)
    : [];
  if (breadcrumb.length > 0) return breadcrumb;

  const heading = extractHeadingLabel(source);
  return heading ? [heading] : [];
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
function parseHit(hit: any): SearchHit {
  const src = hit._source as Record<string, unknown>;
  const highlightFields = (hit.highlight ?? {}) as Record<string, string[]>;
  const highlights = Object.values(highlightFields).flat();

  return {
    id: hit._id as string,
    content: (src.content as string) ?? "",
    score: typeof hit._score === "number" ? hit._score : 0,
    highlights,
    doc_id: (src.row_key as string) ?? "",
    chunk_type: (src.chunk_type as string) ?? null,
    hierarchy_path: (src.hierarchy_path as string) ?? "",
    breadcrumb: resolveBreadcrumb(src),
    chunk_index: (src.chunk_index as number) ?? 0,
    heading_line_count: (src.heading_line_count as number) ?? 0,
    filename: (src.filename as string) ?? undefined,
    dossier_name: (src.dossier_name as string) ?? undefined,
    document_language: (src.document_language as string) ?? undefined,
  };
}

function joinKeywordParts(parts: { text: string; weight: number }[]): string {
  return parts.map((p) => p.text).join(" ");
}

function joinSemanticParts(parts: { text: string; weight: number }[]): string {
  return parts.map((p) => p.text).join(" ");
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
function baseMustNot(): any[] {
  return [{ term: { chunk_type: "TABLE_OF_CONTENT" } }];
}

function calculateRankWindowSize(size: number, from: number): number {
  return Math.max(DEFAULT_RANK_WINDOW_SIZE, from + size * 3);
}

function calculateNumCandidates(rankWindowSize: number): number {
  return Math.min(
    MAX_NUM_CANDIDATES,
    Math.max(DEFAULT_NUM_CANDIDATES, rankWindowSize * 5)
  );
}

function resolveKeywordFields(filters: ActiveFilters | undefined): string[] {
  const documentLanguage = filters?.document_language;
  if (!Array.isArray(documentLanguage) || documentLanguage.length === 0) {
    return [...BASE_KEYWORD_FIELDS, ...ENGLISH_KEYWORD_FIELDS, ...GERMAN_KEYWORD_FIELDS];
  }

  const selected = new Set(documentLanguage);
  const includeEnglish =
    selected.has("ENGLISH") || selected.has("ENGLISH_GERMAN_MIXED");
  const includeGerman =
    selected.has("GERMAN") || selected.has("ENGLISH_GERMAN_MIXED");

  return [
    ...BASE_KEYWORD_FIELDS,
    ...(includeEnglish ? ENGLISH_KEYWORD_FIELDS : []),
    ...(includeGerman ? GERMAN_KEYWORD_FIELDS : []),
  ];
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
function buildRetrieverFilter(filterClauses: any[]): any {
  return {
    bool: {
      ...(filterClauses.length > 0 ? { filter: filterClauses } : {}),
      must_not: baseMustNot(),
    },
  };
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
function buildKeywordRetriever(queryText: string, fields: string[], filterQuery: any): any {
  return {
    standard: {
      query: {
        query_string: {
          query: queryText,
          fields,
          default_operator: "AND",
        },
      },
      filter: filterQuery,
    },
  };
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
function buildSemanticRetriever(queryVector: number[], rankWindowSize: number, filterQuery: any): any {
  return {
    knn: {
      field: VECTOR_FIELD,
      query_vector: queryVector,
      k: rankWindowSize,
      num_candidates: calculateNumCandidates(rankWindowSize),
      filter: filterQuery,
    },
  };
}

async function getIndexVectorDims(client: Client, index: string): Promise<number | null> {
  const cached = indexVectorDimsCache.get(index);
  if (cached !== undefined) return cached;

  const mappingResponse = await client.indices.getMapping({ index });
  const mappingRecord = mappingResponse as unknown as Record<string, unknown>;
  const indexMapping =
    (mappingRecord[index] as Record<string, unknown> | undefined) ??
    (Object.values(mappingRecord)[0] as Record<string, unknown> | undefined);
  const properties = indexMapping?.mappings as
    | { properties?: Record<string, { dims?: number }> }
    | undefined;
  const dims = properties?.properties?.[VECTOR_FIELD]?.dims ?? null;

  indexVectorDimsCache.set(index, dims);
  return dims;
}

async function ensureSemanticCompatibility(
  client: Client,
  index: string,
  queryVectorLength: number
): Promise<{ compatible: boolean; dims: number | null }> {
  const dims = await getIndexVectorDims(client, index);
  return { compatible: dims === queryVectorLength, dims };
}

export async function executeSearch(
  client: Client,
  index: string,
  parsed: ParsedQuery,
  filters: ActiveFilters | undefined,
  size: number,
  cursorStr: string | undefined
): Promise<SearchResponse> {
  const keywordFields = resolveKeywordFields(filters);
  const filterClauses = filters ? buildFilterClauses(filters) : [];
  const cursor = decodeCursor(cursorStr);
  const from = cursor?.from ?? 0;

  const hasKeyword = parsed.totalKeywordWeight > 0;
  const hasSemantic = parsed.totalSemanticWeight > 0;

  if (!hasKeyword && !hasSemantic) {
    return matchAllSearch(client, index, filterClauses, size, from);
  }

  if (hasKeyword && !hasSemantic) {
    return keywordSearch(client, index, parsed, keywordFields, filterClauses, size, from);
  }

  if (!hasKeyword && hasSemantic) {
    return semanticSearch(client, index, parsed, filterClauses, size, from);
  }

  return hybridSearch(client, index, parsed, keywordFields, filterClauses, size, from);
}

async function matchAllSearch(
  client: Client,
  index: string,
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  filterClauses: any[],
  size: number,
  from: number
): Promise<SearchResponse> {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const boolQuery: any = {
    must: [{ match_all: {} }],
    must_not: baseMustNot(),
  };
  if (filterClauses.length > 0) boolQuery.filter = filterClauses;

  const resp = await client.search({
    index,
    size,
    from,
    query: { bool: boolQuery },
    _source: { excludes: [VECTOR_FIELD] },
  });

  const results = resp.hits.hits.map(parseHit);
  const total =
    typeof resp.hits.total === "number"
      ? resp.hits.total
      : resp.hits.total?.value ?? results.length;

  return {
    results,
    total_count: total,
    cursor: from + size < total ? encodeCursor(from + size) : null,
  };
}

async function keywordSearch(
  client: Client,
  index: string,
  parsed: ParsedQuery,
  keywordFields: string[],
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  filterClauses: any[],
  size: number,
  from: number
): Promise<SearchResponse> {
  const queryText = joinKeywordParts(parsed.keywordParts);
  const resp = await client.search({
    index,
    size,
    from,
    retriever: buildKeywordRetriever(
      queryText,
      keywordFields,
      buildRetrieverFilter(filterClauses)
    ),
    highlight: {
      fields: { content: { fragment_size: 150, number_of_fragments: 2 } },
    },
    _source: { excludes: [VECTOR_FIELD] },
  } as any);

  const results = resp.hits.hits.map(parseHit);
  const total =
    typeof resp.hits.total === "number"
      ? resp.hits.total
      : resp.hits.total?.value ?? results.length;

  return {
    results,
    total_count: total,
    cursor: from + size < total ? encodeCursor(from + size) : null,
  };
}

async function semanticSearch(
  client: Client,
  index: string,
  parsed: ParsedQuery,
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  filterClauses: any[],
  size: number,
  from: number
): Promise<SearchResponse> {
  const semanticText = joinSemanticParts(parsed.semanticParts);
  const queryVector = await searchInternals.embedQuery(semanticText);
  const compatibility = await ensureSemanticCompatibility(client, index, queryVector.length);

  if (!compatibility.compatible) {
    throw new Error(
      `Semantic search is not available for index '${index}': ${VECTOR_FIELD} dims ${compatibility.dims ?? "missing"} do not match query dims ${queryVector.length}`
    );
  }

  const rankWindowSize = calculateRankWindowSize(size, from);
  const resp = await client.search({
    index,
    size,
    from,
    retriever: buildSemanticRetriever(
      queryVector,
      rankWindowSize,
      buildRetrieverFilter(filterClauses)
    ),
    highlight: {
      fields: { content: { fragment_size: 150, number_of_fragments: 2 } },
    },
    _source: { excludes: [VECTOR_FIELD] },
  } as any);

  const results = resp.hits.hits.map(parseHit);
  const total =
    typeof resp.hits.total === "number"
      ? resp.hits.total
      : resp.hits.total?.value ?? results.length;

  return {
    results,
    total_count: total,
    cursor: from + size < total ? encodeCursor(from + size) : null,
  };
}

async function hybridSearch(
  client: Client,
  index: string,
  parsed: ParsedQuery,
  keywordFields: string[],
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  filterClauses: any[],
  size: number,
  from: number
): Promise<SearchResponse> {
  const kwText = joinKeywordParts(parsed.keywordParts);
  const semText = joinSemanticParts(parsed.semanticParts);
  const queryVector = await searchInternals.embedQuery(semText);
  const compatibility = await ensureSemanticCompatibility(client, index, queryVector.length);

  if (!compatibility.compatible) {
    return keywordSearch(client, index, parsed, keywordFields, filterClauses, size, from);
  }

  const rankWindowSize = calculateRankWindowSize(size, from);
  const filterQuery = buildRetrieverFilter(filterClauses);
  const resp = await client.search({
    index,
    size,
    from,
    retriever: {
      rrf: {
        rank_constant: 60,
        rank_window_size: rankWindowSize,
        retrievers: [
          {
            retriever: buildKeywordRetriever(kwText, keywordFields, filterQuery),
            weight: parsed.totalKeywordWeight,
          },
          {
            retriever: buildSemanticRetriever(queryVector, rankWindowSize, filterQuery),
            weight: parsed.totalSemanticWeight,
          },
        ],
      },
    },
    highlight: {
      fields: { content: { fragment_size: 150, number_of_fragments: 2 } },
    },
    _source: { excludes: [VECTOR_FIELD] },
  } as any);

  const results = resp.hits.hits.map(parseHit);
  const total =
    typeof resp.hits.total === "number"
      ? resp.hits.total
      : resp.hits.total?.value ?? results.length;

  return {
    results,
    total_count: total,
    cursor: from + size < total ? encodeCursor(from + size) : null,
  };
}
