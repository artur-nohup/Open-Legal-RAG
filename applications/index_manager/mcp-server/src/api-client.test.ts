import assert from "node:assert/strict";
import test from "node:test";

import { apiClientInternals } from "./api-client.js";

test("formats error and explanation together", () => {
  const message = apiClientInternals.formatErrorPayload(
    {
      error: "SQL database connection timed out.",
      explanation: "The database may be waking up from sleep.",
    },
    "HTTP 500",
  );

  assert.equal(
    message,
    "SQL database connection timed out. The database may be waking up from sleep.",
  );
});

test("uses a friendly message for index manager timeouts", () => {
  const message = apiClientInternals.toUserFacingIndexManagerError(
    new Error("upstream request timed out"),
  ).message;

  assert.match(message, /Index manager request timed out\./);
  assert.match(message, /SQL database to wake up from sleep/);
});
