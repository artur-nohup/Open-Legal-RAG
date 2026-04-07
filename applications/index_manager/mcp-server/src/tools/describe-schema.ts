import { z } from "zod";
import type { CallToolResult } from "@modelcontextprotocol/sdk/types.js";
import type { ApiClient } from "../api-client.js";
import { checkAccess } from "../access.js";

export const describeSchemaSchema = z.object({
  scope: z.enum(["tables", "table", "column"]).optional()
    .describe("Granularity to inspect. Default: 'tables'."),
  detail: z.enum(["names", "basic", "full"]).optional()
    .describe("How much metadata to return. names: identifiers only. basic: identifiers + types/flags. full: add defaults, FK targets, notes."),
  subset: z.enum(["auto_join", "pipeline", "all"]).optional()
    .describe("Which part of the schema to inspect. Default: 'auto_join'."),
  table: z.string().optional()
    .describe("Table or view name for scope='table' or scope='column'. Accepts 'name' or 'schema.name'."),
  column: z.string().optional()
    .describe("Column name for scope='column'."),
  search: z.string().optional()
    .describe("Optional case-insensitive filter for scope='tables'."),
  limit: z.number().int().min(1).max(200).optional()
    .describe("Maximum objects to return for scope='tables'. Default 25, max 200."),
});

export type DescribeSchemaInput = z.infer<typeof describeSchemaSchema>;

type SchemaObjectSummary = {
  schema_name: string;
  object_name: string;
  full_name: string;
  object_kind: "table" | "view";
  column_count: number;
  alias: string | null;
  grain: string | null;
  join_key: string | null;
  relation_to_documents: string | null;
  auto_join: boolean;
  pipeline: boolean;
  notes: string | null;
};

type SchemaColumnSummary = {
  ordinal_position: number;
  column_name: string;
  data_type: string;
  is_nullable: boolean;
  flags: string[];
  default_definition: string | null;
  foreign_key_target: string | null;
};

type DescribeSchemaResult =
  | {
      scope: "tables";
      detail: "names" | "basic" | "full";
      subset: "auto_join" | "pipeline" | "all";
      search: string | null;
      total_count: number;
      count: number;
      truncated: boolean;
      objects: SchemaObjectSummary[];
    }
  | {
      scope: "table";
      detail: "names" | "basic" | "full";
      subset: "auto_join" | "pipeline" | "all";
      object: SchemaObjectSummary;
      columns: SchemaColumnSummary[];
    }
  | {
      scope: "column";
      detail: "names" | "basic" | "full";
      subset: "auto_join" | "pipeline" | "all";
      object: SchemaObjectSummary;
      column: SchemaColumnSummary;
    };

export const describeSchemaDescription =
  "Token-efficient database schema discovery for agents. Use this instead of guessing table or column names. " +
  "scope='tables' lists objects, scope='table' lists columns for one table/view, and scope='column' describes one column. " +
  "detail controls granularity: names, basic, or full. subset defaults to auto_join so agents see the most relevant objects first.";

export async function describeSchema(
  apiClient: ApiClient,
  args: DescribeSchemaInput,
): Promise<CallToolResult> {
  checkAccess("describe_schema", "read");

  const params: Record<string, string> = {};
  if (args.scope) params.scope = args.scope;
  if (args.detail) params.detail = args.detail;
  if (args.subset) params.subset = args.subset;
  if (args.table) params.table = args.table;
  if (args.column) params.column = args.column;
  if (args.search) params.search = args.search;
  if (args.limit !== undefined) params.limit = String(args.limit);

  const result = await apiClient.get<DescribeSchemaResult>("/api/schema/describe", params);

  return {
    content: [{ type: "text", text: renderDescribeSchema(result) }],
  };
}

function renderDescribeSchema(result: DescribeSchemaResult): string {
  switch (result.scope) {
    case "tables":
      return renderTables(result);
    case "table":
      return renderTable(result);
    case "column":
      return renderColumn(result);
  }
}

function renderTables(result: Extract<DescribeSchemaResult, { scope: "tables" }>): string {
  const header = [
    `Scope: tables`,
    `Subset: ${result.subset}`,
    `Detail: ${result.detail}`,
    `Matches: ${result.count}/${result.total_count}`,
  ];

  if (result.search) {
    header.push(`Search: ${result.search}`);
  }
  if (result.truncated) {
    header.push("Truncated: yes");
  }

  if (result.objects.length === 0) {
    return `${header.join(" | ")}\n\nNo schema objects found.`;
  }

  const body = result.objects.map((item) => renderObjectLine(item, result.detail));
  return `${header.join(" | ")}\n\n${body.join("\n")}`;
}

function renderTable(result: Extract<DescribeSchemaResult, { scope: "table" }>): string {
  const lines = [
    renderObjectLine(result.object, "full"),
    "",
  ];

  if (result.detail === "names") {
    lines.push(`Columns (${result.columns.length}): ${result.columns.map((column) => column.column_name).join(", ")}`);
    return lines.join("\n");
  }

  const detail = result.detail === "full" ? "full" : "basic";
  lines.push(...result.columns.map((column) => renderColumnLine(column, detail)));
  return lines.join("\n");
}

function renderColumn(result: Extract<DescribeSchemaResult, { scope: "column" }>): string {
  const lines = [
    `${result.object.full_name}.${result.column.column_name}`,
  ];

  if (result.detail !== "names") {
    lines.push(`Type: ${result.column.data_type}`);
    lines.push(`Nullable: ${result.column.is_nullable ? "yes" : "no"}`);
    lines.push(`Flags: ${result.column.flags.length > 0 ? result.column.flags.join(", ") : "-"}`);
  }

  if (result.detail === "full") {
    lines.push(`Default: ${result.column.default_definition ?? "-"}`);
    lines.push(`Foreign key: ${result.column.foreign_key_target ?? "-"}`);
  }

  return lines.join("\n");
}

function renderObjectLine(item: SchemaObjectSummary, detail: "names" | "basic" | "full"): string {
  const parts = [item.full_name];

  if (item.alias) parts.push(`alias=${item.alias}`);
  if (detail !== "names") {
    parts.push(item.object_kind);
    if (item.grain) parts.push(`grain=${item.grain}`);
    if (item.join_key) parts.push(`join=${item.join_key}`);
    if (item.relation_to_documents) parts.push(`relation=${item.relation_to_documents}`);
    if (item.auto_join) parts.push("auto_join");
  }
  if (detail === "full") {
    parts.push(`columns=${item.column_count}`);
    if (item.notes) parts.push(`note=${item.notes}`);
  }

  return parts.join(" | ");
}

function renderColumnLine(column: SchemaColumnSummary, detail: "basic" | "full"): string {
  const parts = [
    `${column.ordinal_position}. ${column.column_name}`,
    column.data_type,
    column.is_nullable ? "null" : "not null",
  ];

  if (column.flags.length > 0) {
    parts.push(column.flags.join(","));
  }

  if (detail === "full") {
    if (column.foreign_key_target) {
      parts.push(`fk=${column.foreign_key_target}`);
    }
    if (column.default_definition) {
      parts.push(`default=${column.default_definition}`);
    }
  }

  return parts.join(" | ");
}
