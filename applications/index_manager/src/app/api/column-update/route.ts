import { NextRequest, NextResponse } from "next/server";
import { sql, getPool } from "@/lib/db";

/** Allowlist of columns that can be updated via pipe_data write_back. */
const WRITABLE_COLUMNS: Record<string, Set<string>> = {
  extraction_outputs: new Set(["extracted_text"]),
  field_extraction_outputs: new Set(["fields", "stopped", "stop_field", "stop_value"]),
  chunking_outputs: new Set(["content"]),
  anonymisation_outputs: new Set(["content"]),
};

/** Tables with composite primary key (row_key + chunk_index). */
const COMPOSITE_KEY_TABLES = new Set(["chunking_outputs", "anonymisation_outputs"]);

/** Columns that must contain valid JSON. */
const JSON_COLUMNS = new Set(["fields"]);

export async function POST(request: NextRequest) {
  try {
    const body = await request.json();
    const { table, column, row_key, chunk_index, value } = body;

    // Validate required fields
    if (!table || typeof table !== "string") {
      return NextResponse.json({ error: "table is required" }, { status: 400 });
    }
    if (!column || typeof column !== "string") {
      return NextResponse.json({ error: "column is required" }, { status: 400 });
    }
    if (!row_key || typeof row_key !== "string") {
      return NextResponse.json({ error: "row_key is required" }, { status: 400 });
    }
    if (value === undefined || value === null) {
      return NextResponse.json({ error: "value is required" }, { status: 400 });
    }

    // Validate chunk_index for composite-key tables
    const isComposite = COMPOSITE_KEY_TABLES.has(table);
    if (isComposite) {
      if (chunk_index === undefined || chunk_index === null || !Number.isInteger(chunk_index) || chunk_index < 0) {
        return NextResponse.json(
          { error: `chunk_index is required for table '${table}' (must be a non-negative integer)` },
          { status: 400 },
        );
      }
    } else if (chunk_index !== undefined && chunk_index !== null) {
      return NextResponse.json(
        { error: "chunk_index is only used with chunking_outputs or anonymisation_outputs" },
        { status: 400 },
      );
    }

    // Validate against allowlist
    const allowedCols = WRITABLE_COLUMNS[table];
    if (!allowedCols || !allowedCols.has(column)) {
      return NextResponse.json(
        { error: `Column '${table}.${column}' is not in the writable allowlist` },
        { status: 403 },
      );
    }

    // Validate JSON columns
    if (JSON_COLUMNS.has(column)) {
      try {
        JSON.parse(String(value));
      } catch {
        return NextResponse.json(
          { error: `Column '${column}' requires valid JSON` },
          { status: 400 },
        );
      }
    }

    const pool = await getPool();

    // Verify row exists
    const checkReq = pool.request();
    checkReq.input("row_key", sql.NVarChar, row_key);
    if (isComposite) {
      checkReq.input("chunk_index", sql.Int, chunk_index);
    }
    const checkResult = await checkReq.query(
      isComposite
        ? `SELECT 1 AS found FROM [${table}] WHERE row_key = @row_key AND chunk_index = @chunk_index`
        : `SELECT 1 AS found FROM [${table}] WHERE row_key = @row_key`
    );
    if (!checkResult.recordset || checkResult.recordset.length === 0) {
      return NextResponse.json(
        { error: isComposite
          ? `No row found in ${table} with row_key '${row_key}' and chunk_index ${chunk_index}`
          : `No row found in ${table} with row_key '${row_key}'` },
        { status: 404 },
      );
    }

    // Update
    const updateReq = pool.request();
    updateReq.input("row_key", sql.NVarChar, row_key);
    updateReq.input("value", sql.NVarChar, String(value));
    if (isComposite) {
      updateReq.input("chunk_index", sql.Int, chunk_index);
    }
    await updateReq.query(
      isComposite
        ? `UPDATE [${table}] SET [${column}] = @value WHERE row_key = @row_key AND chunk_index = @chunk_index`
        : `UPDATE [${table}] SET [${column}] = @value WHERE row_key = @row_key`
    );

    return NextResponse.json({ updated: true, table, column, row_key, ...(isComposite ? { chunk_index } : {}) });
  } catch (e) {
    const message = e instanceof Error ? e.message : "Update failed";
    return NextResponse.json({ error: message }, { status: 500 });
  }
}
