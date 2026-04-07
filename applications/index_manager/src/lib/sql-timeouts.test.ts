import assert from "node:assert/strict";
import test from "node:test";

import {
  buildSleepingDatabaseTimeoutMessage,
  isLikelySleepingDatabaseTimeout,
  toUserFacingSqlTimeoutError,
} from "./sql-timeouts";

test("detects SQL connection timeout while the database is waking up", () => {
  const error = Object.assign(
    new Error("Failed to connect to my-server.database.windows.net:1433 in 15000ms"),
    { code: "ETIMEOUT", name: "ConnectionError" },
  );

  assert.equal(isLikelySleepingDatabaseTimeout(error), true);
});

test("does not treat request execution timeouts as wake-up timeouts", () => {
  const error = Object.assign(
    new Error("Timeout: Request failed to complete in 120000ms"),
    { code: "ETIMEOUT", name: "RequestError" },
  );

  assert.equal(isLikelySleepingDatabaseTimeout(error), false);
});

test("wraps sleeping database timeouts in a user-facing message", () => {
  const original = Object.assign(
    new Error("Connection timeout"),
    { code: "ETIMEOUT", name: "ConnectionError" },
  );

  const wrapped = toUserFacingSqlTimeoutError(original);

  assert.equal(wrapped.message, buildSleepingDatabaseTimeoutMessage());
  assert.equal((wrapped as Error & { cause?: unknown }).cause, original);
});
