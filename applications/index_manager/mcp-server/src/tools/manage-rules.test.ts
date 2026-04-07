import assert from "node:assert/strict";
import test from "node:test";

import type { ApiClient } from "../api-client.js";
import { manageRulesSchema, manageRules } from "./manage-rules.js";

test("manageRulesSchema accepts stringified step_config JSON", () => {
  const parsed = manageRulesSchema.parse({
    action: "create",
    name: "contracts",
    match_sql: "SELECT row_key FROM document_metadata",
    steps: [
      {
        step_id: "indexing",
        enabled: true,
        step_config: "{\"index_name\":\"contracts\",\"metadata_fields\":[],\"include_field_extraction\":false,\"field_extraction_fields\":[],\"breadcrumb_separator\":\" > \",\"chunk_types\":[\"CLAUSE\"]}",
      },
    ],
  });

  assert.deepEqual(parsed.steps?.[0]?.step_config, {
    index_name: "contracts",
    metadata_fields: [],
    include_field_extraction: false,
    field_extraction_fields: [],
    breadcrumb_separator: " > ",
    chunk_types: ["CLAUSE"],
  });
});

test("manageRules create normalizes double-encoded step_config before posting", async () => {
  const originalLevel = process.env.PIPELINE_ACCESS_LEVEL;
  process.env.PIPELINE_ACCESS_LEVEL = "admin";

  try {
    const calls: unknown[] = [];
    const apiClient = {
      get: async () => {
        throw new Error("not used");
      },
      post: async (_path: string, body?: unknown) => {
        calls.push(body);
        return { ok: true };
      },
      put: async () => {
        throw new Error("not used");
      },
      delete: async () => {
        throw new Error("not used");
      },
    } as unknown as ApiClient;

    const parsed = manageRulesSchema.parse({
      action: "create",
      name: "contracts",
      match_sql: "SELECT row_key FROM document_metadata",
      steps: [
        {
          step_id: "indexing",
          enabled: true,
          step_config: "\"{\\\"index_name\\\":\\\"contracts\\\",\\\"metadata_fields\\\":[],\\\"include_field_extraction\\\":false,\\\"field_extraction_fields\\\":[],\\\"breadcrumb_separator\\\":\\\" > \\\",\\\"chunk_types\\\":[\\\"CLAUSE\\\"]}\"",
        },
      ],
    });

    await manageRules(apiClient, parsed);

    assert.deepEqual(calls, [
      {
        name: "contracts",
        description: "",
        match_sql: "SELECT row_key FROM document_metadata",
        priority: 0,
        active: true,
        steps: [
          {
            step_id: "indexing",
            enabled: true,
            step_config: {
              index_name: "contracts",
              metadata_fields: [],
              include_field_extraction: false,
              field_extraction_fields: [],
              breadcrumb_separator: " > ",
              chunk_types: ["CLAUSE"],
            },
          },
        ],
      },
    ]);
  } finally {
    if (originalLevel === undefined) {
      delete process.env.PIPELINE_ACCESS_LEVEL;
    } else {
      process.env.PIPELINE_ACCESS_LEVEL = originalLevel;
    }
  }
});
