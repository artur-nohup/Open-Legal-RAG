import assert from "node:assert/strict";
import test from "node:test";

import { indexManagerClientInternals } from "../src/index-manager-client.js";

test("formats index manager API errors with explanations", () => {
  const message = indexManagerClientInternals.formatErrorPayload(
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

test("maps timeout-like failures to a friendly retry message", () => {
  const message = indexManagerClientInternals.toUserFacingIndexManagerError(
    new Error("socket timed out"),
  ).message;

  assert.match(message, /Index manager request timed out\./);
  assert.match(message, /SQL database to wake up from sleep/);
});
