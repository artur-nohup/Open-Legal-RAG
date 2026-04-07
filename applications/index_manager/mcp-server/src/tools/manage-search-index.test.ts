import assert from "node:assert/strict";
import test from "node:test";

import type { ApiClient } from "../api-client.js";
import { manageSearchIndex, manageSearchIndexSchema } from "./manage-search-index.js";

test("manageSearchIndex delete calls the index delete endpoint", async () => {
  const originalLevel = process.env.PIPELINE_ACCESS_LEVEL;
  process.env.PIPELINE_ACCESS_LEVEL = "admin";

  try {
    const calls: string[] = [];
    const apiClient = {
      get: async () => {
        throw new Error("not used");
      },
      post: async () => {
        throw new Error("not used");
      },
      put: async () => {
        throw new Error("not used");
      },
      delete: async (path: string) => {
        calls.push(path);
        return { attempted: true, index_name: "contracts_v1", status: "deleted" };
      },
    } as unknown as ApiClient;

    const parsed = manageSearchIndexSchema.parse({
      action: "delete",
      index_name: "contracts_v1",
    });

    const result = await manageSearchIndex(apiClient, parsed);

    assert.deepEqual(calls, ["/api/search-indices/contracts_v1"]);
    assert.equal(result.isError, undefined);
    assert.equal(result.content[0]?.type, "text");
    assert.match(String(result.content[0]?.text), /"status": "deleted"/);
  } finally {
    if (originalLevel === undefined) {
      delete process.env.PIPELINE_ACCESS_LEVEL;
    } else {
      process.env.PIPELINE_ACCESS_LEVEL = originalLevel;
    }
  }
});

test("manageSearchIndexSchema rejects invalid index names", () => {
  assert.throws(() => {
    manageSearchIndexSchema.parse({
      action: "delete",
      index_name: "Contracts-V1",
    });
  }, /index_name/);
});
