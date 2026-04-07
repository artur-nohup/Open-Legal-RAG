import { z } from "zod";
import type { CallToolResult } from "@modelcontextprotocol/sdk/types.js";
import type { ApiClient } from "../api-client.js";
import { checkAccess } from "../access.js";

export const getStepSchemasSchema = z.object({
  step_id: z.string().optional()
    .describe("Optional pipeline step identifier. Omit to return schemas for all steps."),
});

export type GetStepSchemasInput = z.infer<typeof getStepSchemasSchema>;

export const getStepSchemasDescription =
  "Fetch machine-readable per-step configuration schemas for pipeline steps. Returns required and optional " +
  "step_config fields, enums, defaults, dependencies, shared chunk/indexing options, and examples. " +
  "Use this instead of relying on prose docs when constructing or updating rule steps.";

export async function getStepSchemas(
  apiClient: ApiClient,
  args: GetStepSchemasInput,
): Promise<CallToolResult> {
  checkAccess("get_step_schemas", "read");

  const params = args.step_id ? { step_id: args.step_id } : undefined;
  const result = await apiClient.get("/api/rules/step-schemas", params);

  return {
    content: [{ type: "text", text: JSON.stringify(result, null, 2) }],
  };
}
