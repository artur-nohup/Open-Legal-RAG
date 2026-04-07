import { z } from "zod";
import type { CallToolResult } from "@modelcontextprotocol/sdk/types.js";
import type { ApiClient } from "../api-client.js";
import { checkAccess } from "../access.js";

const knowledgeKindSchema = z.enum(["memory", "suggestion"]);

export const manageKnowledgeSchema = z.object({
  action: z.enum(["list", "get", "create", "update", "delete"])
    .describe("list: search memories or suggestions. get: fetch one entry. create/update/delete: mutate one entry."),
  kind: knowledgeKindSchema
    .describe("Knowledge entry kind: memory for durable learnings, suggestion for optimization ideas."),
  id: z.number().int().positive().optional()
    .describe("Entry id. Required for get, update, delete."),
  title: z.string().optional()
    .describe("Short title. Required for create."),
  body: z.string().optional()
    .describe("Memory body text. Required for memory create."),
  problem: z.string().optional()
    .describe("Suggestion problem statement. Required for suggestion create."),
  suggestion: z.string().optional()
    .describe("Suggestion recommendation text. Required for suggestion create."),
  rule_id: z.string().nullable().optional()
    .describe("Optional linked rule UUID."),
  status: z.string().optional()
    .describe("Free-form workflow status such as active, archived, open, accepted, rejected."),
  search: z.string().optional()
    .describe("English full-text search query for list."),
  limit: z.number().int().min(1).max(200).optional()
    .describe("Max rows for list. Default 50."),
});

export type ManageKnowledgeInput = z.infer<typeof manageKnowledgeSchema>;

export const manageKnowledgeDescription =
  "Create, read, update, and delete agent knowledge. Use kind='memory' for durable learnings and kind='suggestion' " +
  "for optimization ideas. Both kinds are stored in English full-text indexed tables and can optionally link to a rule via rule_id.";

export async function manageKnowledge(apiClient: ApiClient, args: ManageKnowledgeInput): Promise<CallToolResult> {
  checkAccess("manage_knowledge", args.action);

  let result: unknown;

  switch (args.action) {
    case "list": {
      result = await apiClient.get("/api/agent-knowledge", buildListParams(args));
      break;
    }

    case "get": {
      if (!args.id) return error("id is required for 'get'");
      result = await apiClient.get(`/api/agent-knowledge/${args.kind}/${args.id}`);
      break;
    }

    case "create": {
      const body = buildCreateBody(args);
      if (typeof body === "string") return error(body);
      result = await apiClient.post("/api/agent-knowledge", body);
      break;
    }

    case "update": {
      if (!args.id) return error("id is required for 'update'");
      const body = buildUpdateBody(args);
      result = await apiClient.put(`/api/agent-knowledge/${args.kind}/${args.id}`, body);
      break;
    }

    case "delete": {
      if (!args.id) return error("id is required for 'delete'");
      result = await apiClient.delete(`/api/agent-knowledge/${args.kind}/${args.id}`);
      break;
    }
  }

  return {
    content: [{ type: "text", text: JSON.stringify(result, null, 2) }],
  };
}

function buildListParams(args: ManageKnowledgeInput): Record<string, string> {
  const params: Record<string, string> = { kind: args.kind };
  if (args.search) params.search = args.search;
  if (args.rule_id) params.rule_id = args.rule_id;
  if (args.status) params.status = args.status;
  if (args.limit !== undefined) params.limit = String(args.limit);
  return params;
}

function buildCreateBody(args: ManageKnowledgeInput): Record<string, unknown> | string {
  if (!args.title) return "title is required for 'create'";

  if (args.kind === "memory") {
    if (!args.body) return "body is required for memory 'create'";
    return {
      kind: args.kind,
      title: args.title,
      body: args.body,
      rule_id: args.rule_id ?? null,
      status: args.status,
    };
  }

  if (!args.problem) return "problem is required for suggestion 'create'";
  if (!args.suggestion) return "suggestion is required for suggestion 'create'";

  return {
    kind: args.kind,
    title: args.title,
    problem: args.problem,
    suggestion: args.suggestion,
    rule_id: args.rule_id ?? null,
    status: args.status,
  };
}

function buildUpdateBody(args: ManageKnowledgeInput): Record<string, unknown> {
  const body: Record<string, unknown> = {};
  if (args.title !== undefined) body.title = args.title;
  if (args.body !== undefined) body.body = args.body;
  if (args.problem !== undefined) body.problem = args.problem;
  if (args.suggestion !== undefined) body.suggestion = args.suggestion;
  if (args.rule_id !== undefined) body.rule_id = args.rule_id;
  if (args.status !== undefined) body.status = args.status;
  return body;
}

function error(msg: string): CallToolResult {
  return { content: [{ type: "text", text: `Error: ${msg}` }], isError: true };
}
