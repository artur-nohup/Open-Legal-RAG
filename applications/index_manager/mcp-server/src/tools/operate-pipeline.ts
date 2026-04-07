import { z } from "zod";
import type { CallToolResult } from "@modelcontextprotocol/sdk/types.js";
import type { ApiClient } from "../api-client.js";
import { checkAccess } from "../access.js";

export const operatePipelineSchema = z.object({
  action: z.enum(["preview", "sync", "validate", "rerun", "rerun_errors", "wake"])
    .describe("preview: dry-run match_sql. sync: evaluate all active select_v1 rules. validate: check rule progress. rerun: reset+re-queue steps. rerun_errors: retry failed docs. wake: ping bridge."),
  match_sql: z.string().optional()
    .describe("For 'preview': full SELECT rule query returning row_key. Required."),
  steps: z.array(z.object({
    step_id: z.string().describe("Pipeline step identifier"),
    enabled: z.boolean().describe("Whether step is enabled"),
  })).optional()
    .describe("For 'preview': pipeline steps to simulate. Required."),
  rule_id: z.string().optional()
    .describe("Rule UUID. Required for validate, rerun. Optional for rerun_errors (omit to retry errors globally)."),
  step_ids: z.array(z.string()).optional()
    .describe("For rerun/rerun_errors: step identifiers to reset. Required."),
});

export type OperatePipelineInput = z.infer<typeof operatePipelineSchema>;

export const operatePipelineDescription =
  "Actions that affect pipeline processing state. 'preview' dry-runs a match_sql SELECT query and returns counts " +
  "(new_queued/already_done/would_cancel). " +
  "'sync' evaluates all active rules and enqueues work — call after creating/updating rules. " +
  "Active legacy_where rules are not executed and are reported separately by the API. " +
  "'validate' shows per-step progress for a rule (shouldRun/done/error/stopped counts). " +
  "'rerun' resets specific steps for a rule (requires rule_id + step_ids). " +
  "'rerun_errors' retries only errored documents (requires step_ids; rule_id optional for global retry). " +
  "'wake' pings the pipeline bridge.";

export async function operatePipeline(apiClient: ApiClient, args: OperatePipelineInput): Promise<CallToolResult> {
  checkAccess("operate_pipeline", args.action);

  let result: unknown;

  switch (args.action) {
    case "preview": {
      if (!args.match_sql) return error("match_sql is required for 'preview'");
      if (!args.steps || args.steps.length === 0) return error("steps is required for 'preview'");
      result = await apiClient.post("/api/rules/preview", {
        match_sql: args.match_sql,
        steps: args.steps,
      });
      break;
    }

    case "sync":
      result = await apiClient.post("/api/rules/sync");
      break;

    case "validate": {
      if (!args.rule_id) return error("rule_id is required for 'validate'");
      result = await apiClient.post("/api/rules/validate", { ruleId: args.rule_id });
      break;
    }

    case "rerun": {
      if (!args.rule_id) return error("rule_id is required for 'rerun'");
      if (!args.step_ids || args.step_ids.length === 0) return error("step_ids is required for 'rerun'");
      result = await apiClient.post("/api/rules/rerun", {
        rule_id: args.rule_id,
        step_ids: args.step_ids,
      });
      break;
    }

    case "rerun_errors": {
      if (!args.step_ids || args.step_ids.length === 0) return error("step_ids is required for 'rerun_errors'");
      const body: Record<string, unknown> = { step_ids: args.step_ids };
      if (args.rule_id) body.rule_id = args.rule_id;
      result = await apiClient.post("/api/rules/rerun-errors", body);
      break;
    }

    case "wake":
      result = await apiClient.post("/api/pipeline/wake");
      break;
  }

  return {
    content: [{ type: "text", text: JSON.stringify(result, null, 2) }],
  };
}

function error(msg: string): CallToolResult {
  return { content: [{ type: "text", text: `Error: ${msg}` }], isError: true };
}
