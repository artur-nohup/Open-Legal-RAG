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

export class IndexManagerClient {
  private baseUrl: string;

  constructor(baseUrl?: string) {
    this.baseUrl = (baseUrl || process.env.INDEX_MANAGER_URL || "http://localhost:3000").replace(/\/$/, "");
  }

  async post<T = unknown>(path: string, body?: unknown): Promise<T> {
    try {
      const response = await fetch(new URL(path, this.baseUrl).toString(), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: body !== undefined ? JSON.stringify(body) : undefined,
      });

      const data = await readResponseBody(response);
      if (!response.ok) {
        if ((response.status === 408 || response.status === 504) && data === null) {
          throw new Error(INDEX_MANAGER_TIMEOUT_MESSAGE);
        }

        throw new Error(formatErrorPayload(data, `HTTP ${response.status}`));
      }

      return data as T;
    } catch (error) {
      throw toUserFacingIndexManagerError(error);
    }
  }
}

export const indexManagerClientInternals = {
  formatErrorPayload,
  isTimeoutLikeError,
  toUserFacingIndexManagerError,
};
