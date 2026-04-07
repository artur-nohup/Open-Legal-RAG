import type {
  ChunkerDocument,
  FacetValue,
  SearchResult,
} from "./types";
import type { ActiveFilters } from "./filter-types";

// ---------------------------------------------------------------------------
// Public response types
// ---------------------------------------------------------------------------

export interface SearchClientResponse {
  results: SearchResult[];
  totalCount: number;
  facets: Record<string, FacetValue[]>;
}

// ---------------------------------------------------------------------------
// Search
// ---------------------------------------------------------------------------

export async function search(
  query: string,
  size: number = 50,
  index?: string,
  filters?: ActiveFilters,
  facetFields?: string[]
): Promise<SearchClientResponse> {
  const res = await fetch("/api/search", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ query, size, index, filters, facetFields }),
  });

  if (!res.ok) {
    throw new Error(`Search request failed: ${res.status}`);
  }

  const body = await res.json();

  return {
    results: body.results as SearchResult[],
    totalCount: body.totalCount ?? body.results?.length ?? 0,
    facets: (body.facets as Record<string, FacetValue[]>) ?? {},
  };
}

// ---------------------------------------------------------------------------
// Get a single document (for hierarchy tree)
// ---------------------------------------------------------------------------

const documentCache = new Map<string, ChunkerDocument>();

export async function getDocument(
  docId: string,
  index?: string
): Promise<ChunkerDocument> {
  const cacheKey = index ? `${index}:${docId}` : docId;
  const cached = documentCache.get(cacheKey);
  if (cached) return cached;

  const params = new URLSearchParams();
  if (index) params.set("index", index);
  const query = params.toString();
  const res = await fetch(
    `/api/search/documents/${encodeURIComponent(docId)}${query ? `?${query}` : ""}`
  );
  if (!res.ok) {
    throw new Error(`Failed to fetch document '${docId}': ${res.status}`);
  }

  const doc = (await res.json()) as ChunkerDocument;
  documentCache.set(cacheKey, doc);
  return doc;
}
