import type { SearchDeletionResult, SearchIndexDeleteResult } from "./types";

function getElasticsearchBaseUrl(): string {
  const value = process.env.ELASTICSEARCH_URL;
  if (!value) {
    throw new Error("ELASTICSEARCH_URL is not configured");
  }
  return value.replace(/\/$/, "");
}

function buildAuthHeader(): string | null {
  const username = process.env.ELASTICSEARCH_USERNAME;
  const password = process.env.ELASTICSEARCH_PASSWORD;

  if (!username || !password) {
    return null;
  }

  return `Basic ${Buffer.from(`${username}:${password}`).toString("base64")}`;
}

function buildHeaders(): HeadersInit {
  const auth = buildAuthHeader();
  return {
    "Content-Type": "application/json",
    ...(auth ? { Authorization: auth } : {}),
  };
}

async function readResponseBody(response: Response): Promise<unknown> {
  const text = await response.text();
  if (!text) {
    return null;
  }

  try {
    return JSON.parse(text) as unknown;
  } catch {
    return text;
  }
}

function extractErrorReason(body: unknown, fallback: string): string {
  if (typeof body === "string") {
    const trimmed = body.trim();
    return trimmed || fallback;
  }

  if (body && typeof body === "object") {
    const payload = body as {
      error?: string | {
        reason?: string;
        type?: string;
        root_cause?: Array<{ reason?: string; type?: string }>;
      };
    };

    if (typeof payload.error === "string" && payload.error.trim()) {
      return payload.error.trim();
    }

    if (payload.error && typeof payload.error === "object") {
      const rootCause = Array.isArray(payload.error.root_cause) ? payload.error.root_cause[0] : null;
      return (
        rootCause?.reason ||
        rootCause?.type ||
        payload.error.reason ||
        payload.error.type ||
        fallback
      );
    }
  }

  return fallback;
}

async function deleteByQuery(indexName: string, query: Record<string, unknown>): Promise<SearchDeletionResult> {
  const url = `${getElasticsearchBaseUrl()}/${encodeURIComponent(indexName)}/_delete_by_query?refresh=true&conflicts=proceed`;
  const response = await fetch(url, {
    method: "POST",
    headers: buildHeaders(),
    body: JSON.stringify({ query }),
  });

  if (response.status === 404) {
    return {
      attempted: true,
      index_name: indexName,
      deleted: 0,
      failures: 0,
      status: "deleted",
      error: null,
    };
  }

  const body = (await readResponseBody(response)) as {
    deleted?: number;
    failures?: unknown[];
    error?: string | {
      reason?: string;
      type?: string;
      root_cause?: Array<{ reason?: string; type?: string }>;
    };
  } | null;

  if (!response.ok) {
    const reason = extractErrorReason(body, `HTTP ${response.status}`);
    return {
      attempted: true,
      index_name: indexName,
      deleted: 0,
      failures: body && Array.isArray(body.failures) ? body.failures.length : 1,
      status: "failed",
      error: reason,
    };
  }

  const failures = body && Array.isArray(body.failures) ? body.failures.length : 0;
  return {
    attempted: true,
    index_name: indexName,
    deleted: Number(body?.deleted ?? 0),
    failures,
    status: failures > 0 ? "failed" : "deleted",
    error: failures > 0 ? JSON.stringify(body?.failures) : null,
  };
}

export async function deleteSearchContent(params: {
  indexName: string | null;
  rowKey: string;
  scope: "document" | "chunk";
  chunkIndex?: number | null;
}): Promise<SearchDeletionResult> {
  if (!params.indexName) {
    return {
      attempted: false,
      index_name: null,
      deleted: 0,
      failures: 1,
      status: "failed",
      error: "No Elasticsearch index name was available for deletion",
    };
  }

  if (params.scope === "document") {
    return deleteByQuery(params.indexName, {
      term: { row_key: params.rowKey },
    });
  }

  return deleteByQuery(params.indexName, {
    bool: {
      filter: [
        { term: { row_key: params.rowKey } },
        { term: { chunk_index: params.chunkIndex } },
      ],
    },
  });
}

export async function deleteSearchIndex(indexName: string): Promise<SearchIndexDeleteResult> {
  const url = `${getElasticsearchBaseUrl()}/${encodeURIComponent(indexName)}`;
  const response = await fetch(url, {
    method: "DELETE",
    headers: buildHeaders(),
  });

  if (response.status === 404) {
    return {
      attempted: true,
      index_name: indexName,
      existed: false,
      acknowledged: null,
      status: "deleted",
      error: null,
    };
  }

  const body = (await readResponseBody(response)) as {
    acknowledged?: unknown;
    error?: string | {
      reason?: string;
      type?: string;
      root_cause?: Array<{ reason?: string; type?: string }>;
    };
  } | null;

  if (!response.ok) {
    return {
      attempted: true,
      index_name: indexName,
      existed: true,
      acknowledged: null,
      status: "failed",
      error: extractErrorReason(body, `HTTP ${response.status}`),
    };
  }

  return {
    attempted: true,
    index_name: indexName,
    existed: true,
    acknowledged:
      body && typeof body === "object" && "acknowledged" in body
        ? Boolean(body.acknowledged)
        : null,
    status: "deleted",
    error: null,
  };
}
