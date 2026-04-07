import { z } from "zod";
import type { CallToolResult } from "@modelcontextprotocol/sdk/types.js";
import type { ApiClient } from "../api-client.js";
import { checkAccess } from "../access.js";

const INDEX_NAME_PATTERN = /^[a-z0-9][a-z0-9_-]*$/;

export const manageSearchIndexSchema = z.object({
  action: z.enum(["delete"])
    .describe("delete: remove a single Elasticsearch index without deleting rules, SQL outputs, or the rest of the pipeline."),
  index_name: z.string()
    .regex(INDEX_NAME_PATTERN, "index_name must match ^[a-z0-9][a-z0-9_-]*$")
    .describe("Elasticsearch index name to delete."),
});

export type ManageSearchIndexInput = z.infer<typeof manageSearchIndexSchema>;

export const manageSearchIndexDescription =
  "Delete an Elasticsearch index without deleting pipeline rules, document step state, SQL outputs, or worker infrastructure. " +
  "Currently supports action='delete' for a single index.";

export async function manageSearchIndex(
  apiClient: ApiClient,
  args: ManageSearchIndexInput
): Promise<CallToolResult> {
  checkAccess("manage_search_index", args.action);

  const result = await apiClient.delete(
    `/api/search-indices/${encodeURIComponent(args.index_name)}`
  );

  return {
    content: [{ type: "text", text: JSON.stringify(result, null, 2) }],
  };
}
