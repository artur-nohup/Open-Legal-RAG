import { z } from "zod";
import type { CallToolResult } from "@modelcontextprotocol/sdk/types.js";
import type { ApiClient } from "../api-client.js";
import { checkAccess } from "../access.js";

const PIPELINE_KILL_SWITCH_KEY_HEADER = "x-pipeline-kill-switch-key";
const PIPELINE_KILL_SWITCH_SOURCE_HEADER = "x-pipeline-kill-switch-source";

export const pipelineKillSwitchSchema = z.object({
  action: z.enum(["preview", "execute", "release"])
    .describe("preview: inspect current kill-switch blast radius and get a confirmation phrase. execute: stop worker apps, cancel unfinished SQL work, and clear queues. release: clear the halt bit only; worker apps remain stopped and must be started separately."),
  reason: z.string().optional()
    .describe("Required for 'execute'. Human-readable reason recorded with the kill switch."),
  confirmation: z.string().optional()
    .describe("Required for 'execute'. Must exactly match the confirmation_phrase returned by the latest preview."),
});

export type PipelineKillSwitchInput = z.infer<typeof pipelineKillSwitchSchema>;

export const pipelineKillSwitchDescription =
  "Emergency pipeline kill switch. 'preview' returns the current halted state, worker app status, queue depths, unfinished SQL work, and a confirmation phrase. " +
  "'execute' requires both reason and the exact confirmation phrase, then stops all worker container apps, marks unfinished document_step_state rows as cancelled, deletes unprocessed pipeline_queue rows, and clears worker queues. " +
  "'release' only clears the halt bit; worker apps stay stopped until restarted separately.";

export async function pipelineKillSwitch(
  apiClient: ApiClient,
  args: PipelineKillSwitchInput
): Promise<CallToolResult> {
  checkAccess("pipeline_kill_switch", args.action);
  const killSwitchKey = process.env.PIPELINE_KILL_SWITCH_KEY?.trim();
  if (!killSwitchKey) {
    return error("PIPELINE_KILL_SWITCH_KEY is not configured for the MCP server.");
  }

  const headers = {
    [PIPELINE_KILL_SWITCH_KEY_HEADER]: killSwitchKey,
    [PIPELINE_KILL_SWITCH_SOURCE_HEADER]: "index_manager_mcp",
  };

  let result: unknown;

  switch (args.action) {
    case "preview":
      result = await apiClient.get("/api/pipeline/kill-switch", undefined, { headers });
      break;

    case "execute":
      if (!args.reason?.trim()) return error("reason is required for 'execute'");
      if (!args.confirmation?.trim()) return error("confirmation is required for 'execute'");
      result = await apiClient.post("/api/pipeline/kill-switch", {
        reason: args.reason.trim(),
        confirmation: args.confirmation.trim(),
      }, { headers });
      break;

    case "release":
      result = await apiClient.delete("/api/pipeline/kill-switch", { headers });
      break;
  }

  return {
    content: [{ type: "text", text: JSON.stringify(result, null, 2) }],
  };
}

function error(msg: string): CallToolResult {
  return { content: [{ type: "text", text: `Error: ${msg}` }], isError: true };
}
