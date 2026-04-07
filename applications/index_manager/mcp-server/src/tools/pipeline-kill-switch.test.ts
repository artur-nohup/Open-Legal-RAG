import assert from "node:assert/strict";
import test from "node:test";

import type { ApiClient } from "../api-client.js";
import { pipelineKillSwitchSchema, pipelineKillSwitch } from "./pipeline-kill-switch.js";

test("pipelineKillSwitch execute requires reason and confirmation", async () => {
  const originalLevel = process.env.PIPELINE_ACCESS_LEVEL;
  const originalKillSwitchKey = process.env.PIPELINE_KILL_SWITCH_KEY;
  process.env.PIPELINE_ACCESS_LEVEL = "admin";
  process.env.PIPELINE_KILL_SWITCH_KEY = "test-key";

  try {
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
      delete: async () => {
        throw new Error("not used");
      },
    } as unknown as ApiClient;

    const parsed = pipelineKillSwitchSchema.parse({ action: "execute" });
    const result = await pipelineKillSwitch(apiClient, parsed);

    assert.equal(result.isError, true);
    const first = result.content[0];
    assert.equal(first?.type, "text");
    if (first?.type === "text") {
      assert.match(first.text, /reason is required/i);
    }
  } finally {
    if (originalLevel === undefined) {
      delete process.env.PIPELINE_ACCESS_LEVEL;
    } else {
      process.env.PIPELINE_ACCESS_LEVEL = originalLevel;
    }
    if (originalKillSwitchKey === undefined) {
      delete process.env.PIPELINE_KILL_SWITCH_KEY;
    } else {
      process.env.PIPELINE_KILL_SWITCH_KEY = originalKillSwitchKey;
    }
  }
});

test("pipelineKillSwitch execute posts reason and confirmation", async () => {
  const originalLevel = process.env.PIPELINE_ACCESS_LEVEL;
  const originalKillSwitchKey = process.env.PIPELINE_KILL_SWITCH_KEY;
  process.env.PIPELINE_ACCESS_LEVEL = "admin";
  process.env.PIPELINE_KILL_SWITCH_KEY = "test-key";

  try {
    const calls: unknown[] = [];
    const apiClient = {
      get: async () => {
        throw new Error("not used");
      },
      post: async (_path: string, body?: unknown, init?: RequestInit) => {
        calls.push({ body, headers: init?.headers });
        return { ok: true };
      },
      put: async () => {
        throw new Error("not used");
      },
      delete: async () => {
        throw new Error("not used");
      },
    } as unknown as ApiClient;

    const parsed = pipelineKillSwitchSchema.parse({
      action: "execute",
      reason: "Operator requested emergency stop",
      confirmation: "KILL-ABC123",
    });

    await pipelineKillSwitch(apiClient, parsed);

    assert.deepEqual(calls, [
      {
        body: {
          reason: "Operator requested emergency stop",
          confirmation: "KILL-ABC123",
        },
        headers: {
          "x-pipeline-kill-switch-key": "test-key",
          "x-pipeline-kill-switch-source": "index_manager_mcp",
        },
      },
    ]);
  } finally {
    if (originalLevel === undefined) {
      delete process.env.PIPELINE_ACCESS_LEVEL;
    } else {
      process.env.PIPELINE_ACCESS_LEVEL = originalLevel;
    }
    if (originalKillSwitchKey === undefined) {
      delete process.env.PIPELINE_KILL_SWITCH_KEY;
    } else {
      process.env.PIPELINE_KILL_SWITCH_KEY = originalKillSwitchKey;
    }
  }
});
