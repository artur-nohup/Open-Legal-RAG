const CONNECT_TIMEOUT_PATTERN = /failed to connect to .* in \d+ms/i;
const CONNECTION_TIMEOUT_PATTERN = /\b(connection|login)\b.*\b(timed out|timeout)\b/i;
const CONNECTION_STAGE_PATTERN = /\b(connect|connection|login|handshake)\b/i;
const REQUEST_STAGE_PATTERN = /\brequest\b/i;

export const DEFAULT_SQL_CONNECTION_TIMEOUT_MS = 90_000;
export const DEFAULT_SQL_REQUEST_TIMEOUT_MS = 120_000;

export function buildSleepingDatabaseTimeoutMessage(): string {
  return [
    "SQL database connection timed out.",
    "The database may be waking up from sleep.",
    "That can take tens of seconds, so please wait a moment and try again.",
  ].join(" ");
}

export function isLikelySleepingDatabaseTimeout(error: unknown): boolean {
  if (!(error instanceof Error)) {
    return false;
  }

  if (CONNECT_TIMEOUT_PATTERN.test(error.message) || CONNECTION_TIMEOUT_PATTERN.test(error.message)) {
    return true;
  }

  const codeValue = (error as Error & { code?: unknown }).code;
  const code = typeof codeValue === "string" ? codeValue.toUpperCase() : "";
  const name = error.name.toLowerCase();
  const message = error.message.toLowerCase();
  const mentionsConnection = CONNECTION_STAGE_PATTERN.test(error.message) || name.includes("connection");
  const mentionsRequest = REQUEST_STAGE_PATTERN.test(message);

  return code === "ETIMEOUT" && mentionsConnection && !mentionsRequest;
}

export function toUserFacingSqlTimeoutError(error: unknown): Error {
  if (isLikelySleepingDatabaseTimeout(error)) {
    return new Error(buildSleepingDatabaseTimeoutMessage(), { cause: error });
  }

  if (error instanceof Error) {
    return error;
  }

  return new Error("Unknown error");
}
