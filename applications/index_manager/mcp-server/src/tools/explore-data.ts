import { z } from "zod";
import type { CallToolResult } from "@modelcontextprotocol/sdk/types.js";
import type { ApiClient } from "../api-client.js";
import { checkAccess } from "../access.js";

export const exploreDataSchema = z.object({
  action: z.enum(["query", "stats", "filters", "pipeline_steps"])
    .describe("query: run SQL. stats: pipeline counts. filters: available filter values. pipeline_steps: registered steps."),
  // query action — two modes: full SQL or auto-JOIN
  sql: z.string().optional()
    .describe("Full SQL query (SELECT or WITH/CTE). Mutually exclusive with 'select'. Example: SELECT TOP 10 dm.row_key, dm.filename FROM document_metadata dm"),
  select: z.string().optional()
    .describe("Column expression for auto-JOIN mode — document_metadata is auto-JOINed with all pipeline output tables. Mutually exclusive with 'sql'."),
  where: z.string().optional()
    .describe("WHERE fragment for auto-JOIN mode. Example: dm.extension = 'pdf' AND eo.content_length > 1000"),
  group_by: z.string().optional()
    .describe("GROUP BY clause for auto-JOIN mode"),
  order_by: z.string().optional()
    .describe("ORDER BY clause for auto-JOIN mode"),
  limit: z.number().int().min(1).max(1000).optional()
    .describe("Max rows to return (default 100, max 1000)"),
});

export type ExploreDataInput = z.infer<typeof exploreDataSchema>;

export const exploreDataDescription =
  "Read-only SQL access to the pipeline database. Use 'query' to run any SELECT or WITH (CTE) query — two modes: " +
  "full SQL via 'sql' param, or auto-JOIN mode via 'select'/'where' params (auto-JOINs document_metadata " +
  "with extraction_outputs, field_extraction_outputs, chunking_runs, embedding_runs, anonymisation_runs, " +
  "indexing_outputs using aliases dm, eo, feo, cr, er, ar, io). " +
  "Inspect documents by querying directly: eo.extracted_text for text, feo.fields for LLM-extracted fields, " +
  "cr.chunk_count for chunk stats. For per-chunk content use full SQL: " +
  "SELECT co.* FROM chunking_outputs co WHERE co.row_key = '...' ORDER BY co.chunk_index. " +
  "Full-text search: CONTAINS(eo.extracted_text, 'keyword'). Max 1000 rows. " +
  "For table and column discovery use describe_schema. 'stats'/'filters'/'pipeline_steps' return metadata. " +
  "For dossier exploration use query with GROUP BY dossier_id, dossier_name. " +
  "Call get_guide() first for complete SQL reference.";

export async function exploreData(apiClient: ApiClient, args: ExploreDataInput): Promise<CallToolResult> {
  checkAccess("explore_data", args.action);

  let result: unknown;

  switch (args.action) {
    case "query": {
      const body: Record<string, unknown> = {};
      if (args.sql !== undefined) {
        body.sql = args.sql;
      } else if (args.select !== undefined) {
        body.select = args.select;
        if (args.where) body.where = args.where;
        if (args.group_by) body.group_by = args.group_by;
        if (args.order_by) body.order_by = args.order_by;
        if (args.limit) body.limit = args.limit;
      } else {
        return {
          content: [{ type: "text", text: "Error: query action requires either 'sql' or 'select' parameter" }],
          isError: true,
        };
      }
      result = await apiClient.post("/api/rules/explore", body);
      break;
    }
    case "stats":
      result = await apiClient.get("/api/stats");
      break;
    case "filters": {
      const raw = await apiClient.get<Record<string, unknown>>("/api/filters");
      // Strip dossier_ids — they're bare IDs without names, unusable for agents.
      // Use explore_data(query) with GROUP BY dossier_id, dossier_name instead.
      delete raw.dossier_ids;
      result = raw;
      break;
    }
    case "pipeline_steps":
      result = await apiClient.get("/api/pipeline-steps");
      break;
  }

  return {
    content: [{ type: "text", text: JSON.stringify(result, null, 2) }],
  };
}
