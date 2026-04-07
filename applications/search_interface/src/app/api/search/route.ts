import { NextRequest, NextResponse } from "next/server";
import { getEsClient } from "@/lib/es-client";
import { embedQuery } from "@/lib/embedding-client";
import { parseQuery } from "@/lib/query-parser";

const DEFAULT_INDEX = process.env.ES_INDEX_NAME || "nda_documents_hq_d1536";
const VECTOR_FIELD = "content_vector";
const BROWSE_SENTINEL_QUERY = "*";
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

type FilterValue =
  | string[]
  | { min?: number; max?: number }
  | { from?: string; to?: string }
  | boolean;

type ActiveFilters = Record<string, FilterValue>;

interface SearchBody {
  query?: string;
  size?: number;
  index?: string;
  filters?: ActiveFilters;
  facetFields?: string[];
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
function buildFilterClauses(filters: ActiveFilters): any[] {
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

function buildAggs(
  facetFields: string[]
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
): Record<string, any> | undefined {
  if (facetFields.length === 0) return undefined;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const aggs: Record<string, any> = {};
  for (const field of facetFields) {
    aggs[`facet_${field}`] = { terms: { field, size: 50 } };
  }
  return aggs;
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

async function getIndexVectorDims(
  client: ReturnType<typeof getEsClient>,
  indexName: string
): Promise<number | null> {
  const cached = indexVectorDimsCache.get(indexName);
  if (cached !== undefined) return cached;

  const mappingResponse = await client.indices.getMapping({ index: indexName });
  const indexMapping =
    mappingResponse[indexName] ??
    Object.values(mappingResponse)[0];
  const dims =
    (indexMapping?.mappings?.properties as
      | Record<string, { dims?: number }>
      | undefined)?.[VECTOR_FIELD]?.dims ?? null;

  indexVectorDimsCache.set(indexName, dims);
  return dims;
}

async function ensureSemanticCompatibility(
  client: ReturnType<typeof getEsClient>,
  indexName: string,
  queryVectorLength: number
): Promise<{ compatible: boolean; dims: number | null }> {
  const dims = await getIndexVectorDims(client, indexName);
  return { compatible: dims === queryVectorLength, dims };
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
function parseHit(hit: any) {
  const src = hit._source as Record<string, unknown>;
  const highlightFields = (hit.highlight ?? {}) as Record<string, string[]>;
  const highlights = Object.values(highlightFields).flat();
  const hierarchyPath = (src.hierarchy_path as string) ?? "";

  return {
    chunk: {
      id: hit._id as string,
      doc_id: (src.row_key as string) ?? "",
      content: (src.content as string) ?? "",
      start_line: 0,
      end_line: 0,
      depth: hierarchyPath ? hierarchyPath.split(".").length : 0,
      hierarchy_path: hierarchyPath,
      chunk_type: (src.chunk_type as string) ?? null,
      document_title: (src.filename as string) ?? (src.row_key as string) ?? "",
      breadcrumb: resolveBreadcrumb(src),
      content_with_context: (src.content_with_context as string) ?? "",
      chunk_index: (src.chunk_index as number) ?? 0,
      heading_line_count: (src.heading_line_count as number) ?? 0,
      is_synthetic: false,
      content_source: "stored" as const,
      filename: (src.filename as string) ?? undefined,
      dossier_name: (src.dossier_name as string) ?? undefined,
      extension: (src.extension as string) ?? undefined,
      document_language: (src.document_language as string) ?? undefined,
    },
    score: typeof hit._score === "number" ? hit._score : 0,
    highlights,
  };
}

function formatFacetLabel(field: string, value: string): string {
  if (field !== "document_language") return value;

  switch (value) {
    case "ENGLISH":
      return "English";
    case "GERMAN":
      return "German";
    case "ENGLISH_GERMAN_MIXED":
      return "Mixed";
    case "OTHER":
      return "Other";
    default:
      return value;
  }
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
function formatResponse(esResponse: any) {
  const facets: Record<string, { value: string; label?: string; count: number }[]> = {};
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const aggregations = esResponse.aggregations as Record<string, any> | undefined;
  if (aggregations) {
    for (const [key, agg] of Object.entries(aggregations)) {
      if (!key.startsWith("facet_") || !agg.buckets) continue;

      const field = key.slice("facet_".length);
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      facets[field] = agg.buckets.map((bucket: any) => ({
        value: String(bucket.key),
        label: formatFacetLabel(field, String(bucket.key)),
        count: bucket.doc_count,
      }));
    }
  }

  const seen = new Set<string>();
  const results = [];

  for (const hit of esResponse.hits.hits) {
    const id = hit._id as string;
    if (seen.has(id)) continue;
    seen.add(id);
    results.push(parseHit(hit));
  }

  return {
    results,
    totalCount:
      typeof esResponse.hits.total === "number"
        ? esResponse.hits.total
        : esResponse.hits.total?.value ?? results.length,
    facets,
  };
}

export async function POST(request: NextRequest) {
  const body = (await request.json()) as SearchBody;
  const { size = 50, index, filters, facetFields } = body;
  const query =
    body.query?.trim() === BROWSE_SENTINEL_QUERY ? "" : (body.query ?? "");

  const indexName = index || DEFAULT_INDEX;
  const client = getEsClient();
  const parsed = parseQuery(query);
  const keywordFields = resolveKeywordFields(filters);

  const filterClauses = filters ? buildFilterClauses(filters) : [];
  const aggs = buildAggs(facetFields ?? []);

  const hasKeyword = parsed.totalKeywordWeight > 0;
  const hasSemantic = parsed.totalSemanticWeight > 0;

  try {
    let results;

    if (!hasKeyword && !hasSemantic) {
      results = await matchAllSearch(client, indexName, filterClauses, size, aggs);
    } else if (hasKeyword && !hasSemantic) {
      results = await keywordSearch(client, indexName, parsed, keywordFields, filterClauses, size, aggs);
    } else if (!hasKeyword && hasSemantic) {
      results = await semanticSearch(client, indexName, parsed, filterClauses, size, aggs);
    } else {
      results = await hybridSearch(client, indexName, parsed, keywordFields, filterClauses, size, aggs);
    }

    return NextResponse.json(results);
  } catch (err) {
    console.error("Elasticsearch search failed:", err);
    return NextResponse.json(
      { error: "Search failed", details: String(err) },
      { status: 500 }
    );
  }
}

async function matchAllSearch(
  client: ReturnType<typeof getEsClient>,
  indexName: string,
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  filterClauses: any[],
  size: number,
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  aggs: Record<string, any> | undefined
) {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const boolQuery: any = {
    must: [{ match_all: {} }],
    must_not: baseMustNot(),
  };
  if (filterClauses.length > 0) boolQuery.filter = filterClauses;

  const esResponse = await client.search({
    index: indexName,
    size,
    query: { bool: boolQuery },
    aggs,
    _source: { excludes: [VECTOR_FIELD] },
  });

  return formatResponse(esResponse);
}

async function keywordSearch(
  client: ReturnType<typeof getEsClient>,
  indexName: string,
  parsed: ReturnType<typeof parseQuery>,
  keywordFields: string[],
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  filterClauses: any[],
  size: number,
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  aggs: Record<string, any> | undefined
) {
  const queryText = parsed.keywordParts.map((p) => p.text).join(" ");

  const esResponse = await client.search({
    index: indexName,
    size,
    retriever: buildKeywordRetriever(
      queryText,
      keywordFields,
      buildRetrieverFilter(filterClauses)
    ),
    highlight: {
      fields: { content: { fragment_size: 150, number_of_fragments: 2 } },
    },
    aggs,
    _source: { excludes: [VECTOR_FIELD] },
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
  } as any);

  return formatResponse(esResponse);
}

async function semanticSearch(
  client: ReturnType<typeof getEsClient>,
  indexName: string,
  parsed: ReturnType<typeof parseQuery>,
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  filterClauses: any[],
  size: number,
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  aggs: Record<string, any> | undefined
) {
  const semText = parsed.semanticParts.map((p) => p.text).join(" ");
  const queryVector = await embedQuery(semText);
  const compatibility = await ensureSemanticCompatibility(
    client,
    indexName,
    queryVector.length
  );

  if (!compatibility.compatible) {
    throw new Error(
      `Semantic search is not available for index '${indexName}': ${VECTOR_FIELD} dims ${compatibility.dims ?? "missing"} do not match query dims ${queryVector.length}`
    );
  }

  const rankWindowSize = calculateRankWindowSize(size, 0);
  const esResponse = await client.search({
    index: indexName,
    size,
    retriever: buildSemanticRetriever(
      queryVector,
      rankWindowSize,
      buildRetrieverFilter(filterClauses)
    ),
    highlight: {
      fields: { content: { fragment_size: 150, number_of_fragments: 2 } },
    },
    aggs,
    _source: { excludes: [VECTOR_FIELD] },
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
  } as any);

  return formatResponse(esResponse);
}

async function hybridSearch(
  client: ReturnType<typeof getEsClient>,
  indexName: string,
  parsed: ReturnType<typeof parseQuery>,
  keywordFields: string[],
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  filterClauses: any[],
  size: number,
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  aggs: Record<string, any> | undefined
) {
  const kwText = parsed.keywordParts.map((p) => p.text).join(" ");
  const semText = parsed.semanticParts.map((p) => p.text).join(" ");
  const queryVector = await embedQuery(semText);
  const compatibility = await ensureSemanticCompatibility(
    client,
    indexName,
    queryVector.length
  );

  if (!compatibility.compatible) {
    return keywordSearch(client, indexName, parsed, keywordFields, filterClauses, size, aggs);
  }

  const rankWindowSize = calculateRankWindowSize(size, 0);
  const filterQuery = buildRetrieverFilter(filterClauses);
  const esResponse = await client.search({
    index: indexName,
    size,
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
    aggs,
    _source: { excludes: [VECTOR_FIELD] },
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
  } as any);

  return formatResponse(esResponse);
}
