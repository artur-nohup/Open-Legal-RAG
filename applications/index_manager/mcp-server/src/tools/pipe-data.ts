import { z } from "zod";
import type { CallToolResult } from "@modelcontextprotocol/sdk/types.js";
import type { ApiClient } from "../api-client.js";
import { checkAccess } from "../access.js";
import { validateCommand } from "../blocked-commands.js";
import { execPipedCommand } from "../stdin-command.js";

const READABLE_TABLES = new Set([
  "document_metadata", "document_system_state",
  "extraction_outputs", "field_extraction_outputs",
  "chunking_runs", "chunking_outputs",
  "embedding_runs", "anonymisation_runs", "anonymisation_outputs",
  "indexing_outputs",
]);

const COMPOSITE_KEY_TABLES = new Set(["chunking_outputs", "anonymisation_outputs"]);

const WRITABLE_COLUMNS: Record<string, Set<string>> = {
  extraction_outputs: new Set(["extracted_text"]),
  field_extraction_outputs: new Set(["fields", "stopped", "stop_field", "stop_value"]),
  chunking_outputs: new Set(["content"]),
  anonymisation_outputs: new Set(["content"]),
};

export const pipeDataSchema = z.object({
  // Mode 1: Pipeline table cell (shorthand)
  table: z.string().optional()
    .describe("Table name (e.g. 'extraction_outputs', 'field_extraction_outputs'). Used with column + row_key."),
  column: z.string().optional()
    .describe("Column name (e.g. 'extracted_text', 'fields'). Used with table + row_key."),
  row_key: z.string().optional()
    .describe("Row key to identify the document. Used with table + column."),
  row_keys: z.array(z.string()).max(20).optional()
    .describe("Multiple row_keys for batch inspection. Used with table + column. Max 20. Mutually exclusive with row_key."),
  chunk_index: z.number().int().min(0).optional()
    .describe("Chunk index for composite-key tables (chunking_outputs, anonymisation_outputs). Required for these tables."),

  // Mode 2: Arbitrary single-cell SQL
  sql: z.string().optional()
    .describe("Single-cell SQL query for JOINs or composite keys (e.g. chunking_outputs with chunk_index). Must return exactly 1 row, 1 column."),

  // Bash command
  command: z.string()
    .describe("Bash command to pipe the value through (value is stdin). Examples: 'head -50', 'jq .title', 'grep -n keyword', 'wc -l'"),

  // Write back
  write_back: z.boolean().optional()
    .describe("Save the command's stdout back to the source cell (default: false). Only works with table/column/row_key mode on allowlisted columns."),

  // Timeout
  timeout: z.number().int().min(1000).max(120000).optional()
    .describe("Command timeout in ms (default 30000, max 120000)"),
});

export type PipeDataInput = z.infer<typeof pipeDataSchema>;

export const pipeDataDescription =
  "Inspect and fix pipeline output data by piping cell values through bash commands. " +
  "The cell value is passed as stdin — never put large values in the command string. " +
  "Two targeting modes: (1) table/column/row_key shorthand for simple lookups, " +
  "(2) sql for JOINs or composite keys (e.g. chunking_outputs with chunk_index). " +
  "Batch mode: use row_keys (array, max 20) instead of row_key to inspect multiple documents " +
  "in one call — ideal for false-positive analysis. Batch mode does not support write_back or sql. " +
  "Set write_back: true to save the transformed output (allowlisted columns only: " +
  "extraction_outputs.extracted_text, field_extraction_outputs.fields, chunking_outputs.content, " +
  "anonymisation_outputs.content). " +
  "For rule SQL or step_config edits, use manage_rules with action='patch'. " +
  "Examples: head -50 on extracted_text, jq .title on feo.fields, grep -n 'keyword', wc -l.";

async function fetchCellByShorthand(
  apiClient: ApiClient,
  table: string,
  column: string,
  rowKey: string,
  chunkIndex: number | undefined,
): Promise<string> {
  const whereClause = COMPOSITE_KEY_TABLES.has(table)
    ? `row_key = '${rowKey.replace(/'/g, "''")}' AND chunk_index = ${chunkIndex}`
    : `row_key = '${rowKey.replace(/'/g, "''")}'`;
  const result = await apiClient.post<{ rows: Record<string, unknown>[] }>("/api/rules/explore", {
    sql: `SELECT TOP 1 [${column}] FROM [${table}] WHERE ${whereClause}`,
  });
  if (!result.rows || result.rows.length === 0) {
    throw new Error(`No row found in ${table} with row_key '${rowKey}'`);
  }
  const val = result.rows[0][column];
  return val === null || val === undefined ? "" : typeof val === "object" ? JSON.stringify(val) : String(val);
}

export async function pipeData(apiClient: ApiClient, args: PipeDataInput): Promise<CallToolResult> {
  // Determine access level based on write_back
  checkAccess("pipe_data", args.write_back ? "edit" : "pipe");

  // Validate row_key / row_keys mutual exclusivity
  const hasBatch = args.row_keys !== undefined && args.row_keys.length > 0;
  const hasSingleKey = args.row_key !== undefined;

  if (hasBatch && hasSingleKey) {
    return error("Provide either row_key or row_keys, not both");
  }

  // Validate exactly one targeting mode
  const hasShorthand = args.table !== undefined || args.column !== undefined || hasSingleKey || hasBatch;
  const hasSql = args.sql !== undefined;

  if (hasShorthand && hasSql) {
    return error("Provide either table/column/row_key OR sql, not both");
  }
  if (!hasShorthand && !hasSql) {
    return error("Provide table/column/row_key or sql to target a cell");
  }

  // Validate command
  const cmdError = validateCommand(args.command);
  if (cmdError) return error(cmdError);

  // Batch mode constraints
  if (hasBatch) {
    if (args.write_back) {
      return error("write_back is not supported in batch mode");
    }
    if (hasSql) {
      return error("sql mode is not supported in batch mode");
    }
  }

  // Validate shorthand mode completeness
  if (hasShorthand) {
    if (!args.table || !args.column || (!hasSingleKey && !hasBatch)) {
      return error("All three of table, column, and row_key (or row_keys) are required in shorthand mode");
    }
    if (!READABLE_TABLES.has(args.table)) {
      return error(`Table '${args.table}' is not allowed. Allowed: ${[...READABLE_TABLES].join(", ")}`);
    }
    if (COMPOSITE_KEY_TABLES.has(args.table) && args.chunk_index === undefined) {
      return error(`chunk_index is required for table '${args.table}' (composite key: row_key + chunk_index)`);
    }
    if (!COMPOSITE_KEY_TABLES.has(args.table) && args.chunk_index !== undefined) {
      return error("chunk_index is only used with chunking_outputs or anonymisation_outputs");
    }
  }

  // Validate write_back constraints
  if (args.write_back) {
    if (hasSql) {
      return error("write_back only works with table/column/row_key mode (cannot determine write target from arbitrary SQL)");
    }
    const writableCols = WRITABLE_COLUMNS[args.table!];
    if (!writableCols || !writableCols.has(args.column!)) {
      const allowed = Object.entries(WRITABLE_COLUMNS)
        .flatMap(([t, cols]) => [...cols].map(c => `${t}.${c}`))
        .join(", ");
      return error(`Column '${args.table}.${args.column}' is not writable. Writable: ${allowed}`);
    }
  }

  const timeout = args.timeout ?? 30000;

  // --- Batch mode ---
  if (hasBatch) {
    const results: string[] = [];

    for (const rowKey of args.row_keys!) {
      let output: string;
      try {
        const cellValue = await fetchCellByShorthand(apiClient, args.table!, args.column!, rowKey, args.chunk_index);
        const { stdout, stderr } = await execPipedCommand(args.command, cellValue, timeout);
        output = stdout || "(no output)";
        if (stderr) output += `\nstderr:\n${stderr}`;
      } catch (e) {
        output = `Error: ${e instanceof Error ? e.message : String(e)}`;
      }
      results.push(`=== ${rowKey} ===\n${output}`);
    }

    return { content: [{ type: "text", text: results.join("\n\n") }] };
  }

  // --- Single mode ---

  // Fetch the cell value
  let cellValue: string;
  try {
    if (hasShorthand) {
      cellValue = await fetchCellByShorthand(apiClient, args.table!, args.column!, args.row_key!, args.chunk_index);
    } else {
      const result = await apiClient.post<{ rows: Record<string, unknown>[], columns: string[] }>("/api/rules/explore", {
        sql: args.sql,
      });
      if (!result.rows || result.rows.length === 0) {
        return error("SQL returned no rows");
      }
      if (result.rows.length > 1) {
        return error(`SQL returned ${result.rows.length} rows — must return exactly 1`);
      }
      if (!result.columns || result.columns.length !== 1) {
        return error(`SQL returned ${result.columns?.length ?? 0} columns — must return exactly 1`);
      }
      const val = result.rows[0][result.columns[0]];
      cellValue = val === null || val === undefined ? "" : typeof val === "object" ? JSON.stringify(val) : String(val);
    }
  } catch (e) {
    return error(`Failed to fetch value: ${e instanceof Error ? e.message : String(e)}`);
  }

  // Execute bash command with value as stdin
  let stdout: string;
  let stderr: string;
  try {
    const result = await execPipedCommand(args.command, cellValue, timeout);
    stdout = result.stdout;
    stderr = result.stderr;
  } catch (e: unknown) {
    const msg = e instanceof Error ? e.message : String(e);
    return error(`Command failed: ${msg}`);
  }

  // Write back if requested
  if (args.write_back) {
    try {
      await apiClient.post("/api/column-update", {
        table: args.table,
        column: args.column,
        row_key: args.row_key,
        chunk_index: args.chunk_index,
        value: stdout.trimEnd(),
      });
    } catch (e) {
      return error(`Write-back failed: ${e instanceof Error ? e.message : String(e)}`);
    }

    const parts = [`Written back to ${args.table}.${args.column} (row_key: ${args.row_key})`];
    if (stdout.length > 500) {
      parts.push(`Output preview (first 500 chars):\n${stdout.slice(0, 500)}...`);
    } else {
      parts.push(`Output:\n${stdout}`);
    }
    if (stderr) parts.push(`stderr:\n${stderr}`);
    return { content: [{ type: "text", text: parts.join("\n\n") }] };
  }

  // Return output
  const parts: string[] = [];
  if (stdout) {
    parts.push(stdout);
  } else {
    parts.push("(no output)");
  }
  if (stderr) {
    parts.push(`\nstderr:\n${stderr}`);
  }

  return { content: [{ type: "text", text: parts.join("") }] };
}

function error(msg: string): CallToolResult {
  return { content: [{ type: "text", text: `Error: ${msg}` }], isError: true };
}
