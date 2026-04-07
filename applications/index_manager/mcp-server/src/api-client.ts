/**
 * Typed HTTP client for index_manager API endpoints.
 * All methods return parsed JSON or throw on HTTP errors.
 */

const INDEX_MANAGER_TIMEOUT_MESSAGE =
  "Index manager request timed out. It may still be waiting for the SQL database to wake up from sleep. Please wait a moment and try again.";

type ErrorPayload = {
  error?: string;
  explanation?: string;
};

function isTimeoutLikeError(error: unknown): boolean {
  return (
    error instanceof Error &&
    (error.name === "AbortError" ||
      error.name === "TimeoutError" ||
      /timed out/i.test(error.message))
  );
}

function formatErrorPayload(data: unknown, fallback: string): string {
  if (typeof data === "string") {
    const trimmed = data.trim();
    return trimmed || fallback;
  }

  if (data && typeof data === "object") {
    const payload = data as ErrorPayload;
    const message = typeof payload.error === "string" && payload.error.trim()
      ? payload.error.trim()
      : fallback;
    const explanation = typeof payload.explanation === "string" && payload.explanation.trim()
      ? payload.explanation.trim()
      : "";

    return explanation ? `${message} ${explanation}` : message;
  }

  return fallback;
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

function toUserFacingIndexManagerError(error: unknown): Error {
  if (
    error instanceof Error &&
    (error.message.startsWith("SQL database connection timed out.") ||
      error.message.startsWith("Index manager request timed out."))
  ) {
    return error;
  }

  if (isTimeoutLikeError(error)) {
    return new Error(INDEX_MANAGER_TIMEOUT_MESSAGE, { cause: error });
  }

  if (error instanceof Error) {
    return error;
  }

  return new Error("Index manager request failed");
}

export class ApiClient {
  private baseUrl: string;

  constructor(baseUrl?: string) {
    this.baseUrl = (baseUrl || process.env.INDEX_MANAGER_URL || "http://localhost:3000").replace(/\/$/, "");
  }

  async get<T = unknown>(path: string, params?: Record<string, string>, init?: RequestInit): Promise<T> {
    const url = new URL(path, this.baseUrl);
    if (params) {
      for (const [k, v] of Object.entries(params)) {
        if (v !== undefined && v !== null) url.searchParams.set(k, v);
      }
    }
    return this.request<T>(url.toString(), {
      ...init,
      method: "GET",
    });
  }

  async post<T = unknown>(path: string, body?: unknown, init?: RequestInit): Promise<T> {
    return this.request<T>(new URL(path, this.baseUrl).toString(), {
      ...init,
      method: "POST",
      headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  }

  async put<T = unknown>(path: string, body?: unknown, init?: RequestInit): Promise<T> {
    return this.request<T>(new URL(path, this.baseUrl).toString(), {
      ...init,
      method: "PUT",
      headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  }

  async delete<T = unknown>(path: string, init?: RequestInit): Promise<T> {
    return this.request<T>(new URL(path, this.baseUrl).toString(), {
      ...init,
      method: "DELETE",
    });
  }

  private async request<T>(url: string, init: RequestInit): Promise<T> {
    try {
      const res = await fetch(url, init);
      const data = await readResponseBody(res);

      if (!res.ok) {
        if ((res.status === 408 || res.status === 504) && data === null) {
          throw new Error(INDEX_MANAGER_TIMEOUT_MESSAGE);
        }

        throw new Error(formatErrorPayload(data, `HTTP ${res.status}`));
      }

      return data as T;
    } catch (error) {
      throw toUserFacingIndexManagerError(error);
    }
  }
}

export const apiClientInternals = {
  formatErrorPayload,
  isTimeoutLikeError,
  toUserFacingIndexManagerError,
};
