import { NextRequest, NextResponse } from "next/server";
import { sql, getPool } from "@/lib/db";
import { stripSqlComments } from "@/lib/sql-validation";

const MAX_ROWS = 1000;
const DEFAULT_LIMIT = 100;

// Forbidden patterns for explore queries. Similar to the rule SQL validator
// in sql-validation.ts but enforces that the query must start with SELECT or WITH.
// The user's SQL is validated here; the server-side wrapper that calls
// EXECUTE AS / sp_executesql is applied after validation.
const FORBIDDEN_PATTERNS: [RegExp, string][] = [
  [/;\s*/g, "Semicolons are not allowed"],
  [/\b(INSERT|UPDATE|DELETE|MERGE|TRUNCATE)\b/i, "DML statements are not allowed"],
  [/\b(CREATE|ALTER|DROP)\b/i, "DDL statements are not allowed"],
  [/\b(EXEC|EXECUTE)\b/i, "EXEC/EXECUTE is not allowed"],
  [/\b(xp_|sp_)\w/i, "System procedure calls are not allowed"],
  [/\b(GRANT|REVOKE|DENY)\b/i, "Permission statements are not allowed"],
  [/\b(SHUTDOWN|KILL|RECONFIGURE)\b/i, "Server commands are not allowed"],
  [/\b(OPENROWSET|OPENDATASOURCE|OPENQUERY)\b/i, "External data access is not allowed"],
  [/\b(BULK\s+INSERT)\b/i, "BULK INSERT is not allowed"],
  [/\bWAITFOR\b/i, "WAITFOR is not allowed"],
  [/\bINTO\b/i, "INTO is not allowed"],
];

// Auto-JOIN base clause for quick exploration. All pipeline output tables are
// LEFT JOINed so that any column can be referenced without explicit FROM/JOIN
// in auto-JOIN mode.
const BASE_FROM = `FROM document_metadata dm
LEFT JOIN document_system_state sys ON sys.row_key = dm.row_key
LEFT JOIN extraction_outputs eo ON eo.row_key = dm.row_key
LEFT JOIN field_extraction_outputs feo ON feo.row_key = dm.row_key
LEFT JOIN chunking_runs cr ON cr.row_key = dm.row_key
LEFT JOIN embedding_runs er ON er.row_key = dm.row_key
LEFT JOIN anonymisation_runs ar ON ar.row_key = dm.row_key
LEFT JOIN indexing_outputs io ON io.row_key = dm.row_key`;

// ---------------------------------------------------------------------------
// Mode 1: Full SQL validation
// ---------------------------------------------------------------------------
function validateExploreSql(exploreSql: string): { valid: boolean; error?: string } {
  if (!exploreSql?.trim()) {
    return { valid: false, error: "SQL query cannot be empty" };
  }

  const upper = exploreSql.trim().toUpperCase();
  if (!upper.startsWith("SELECT") && !upper.startsWith("WITH")) {
    return { valid: false, error: "Explore queries must start with SELECT or WITH" };
  }

  for (const [pattern, message] of FORBIDDEN_PATTERNS) {
    if (pattern.test(exploreSql)) {
      // Reset lastIndex for global regexes
      pattern.lastIndex = 0;
      return { valid: false, error: message };
    }
  }

  return { valid: true };
}

// ---------------------------------------------------------------------------
// Mode 2: Auto-JOIN fragment validation
// ---------------------------------------------------------------------------
function validateFragment(
  fragment: string,
  label: string,
): { valid: boolean; error?: string } {
  if (!fragment?.trim()) {
    return { valid: false, error: `${label} cannot be empty` };
  }

  for (const [pattern, message] of FORBIDDEN_PATTERNS) {
    if (pattern.test(fragment)) {
      pattern.lastIndex = 0;
      return { valid: false, error: `${label}: ${message}` };
    }
  }

  return { valid: true };
}

function buildAutoJoinSql(body: {
  select: string;
  where?: string;
  group_by?: string;
  order_by?: string;
  limit?: number;
}): { valid: boolean; sql?: string; error?: string } {
  // Validate select (required)
  const selectVal = validateFragment(body.select, "select");
  if (!selectVal.valid) return selectVal;

  // Validate optional clauses
  if (body.where) {
    const whereVal = validateFragment(body.where, "where");
    if (!whereVal.valid) return whereVal;
  }
  if (body.group_by) {
    const groupVal = validateFragment(body.group_by, "group_by");
    if (!groupVal.valid) return groupVal;
  }
  if (body.order_by) {
    const orderVal = validateFragment(body.order_by, "order_by");
    if (!orderVal.valid) return orderVal;
  }

  // Validate limit
  const limit = body.limit ?? DEFAULT_LIMIT;
  if (typeof limit !== "number" || !Number.isInteger(limit) || limit < 1 || limit > MAX_ROWS) {
    return {
      valid: false,
      error: `limit must be an integer between 1 and ${MAX_ROWS}`,
    };
  }

  // Build query
  const parts: string[] = [
    `SELECT TOP ${limit} ${body.select}`,
    BASE_FROM,
  ];

  if (body.where) {
    parts.push(`WHERE ${body.where}`);
  }
  if (body.group_by) {
    parts.push(`GROUP BY ${body.group_by}`);
  }
  if (body.order_by) {
    parts.push(`ORDER BY ${body.order_by}`);
  }

  return { valid: true, sql: parts.join("\n") };
}

// ---------------------------------------------------------------------------
// Shared query execution
// ---------------------------------------------------------------------------
async function executeExploreSql(exploreSql: string) {
  const pool = await getPool();
  const req = pool.request();
  req.input("explore_sql", sql.NVarChar, exploreSql);

  // Run under rule_validator user for safety (SELECT-only permissions).
  // SET ROWCOUNT caps the result to MAX_ROWS + 1 so we can detect truncation.
  const result = await req.query(`
    SET ROWCOUNT ${MAX_ROWS + 1};
    EXECUTE AS USER = 'rule_validator';
    BEGIN TRY
      EXEC sp_executesql @explore_sql;
    END TRY
    BEGIN CATCH
      DECLARE @err NVARCHAR(4000) = ERROR_MESSAGE();
      REVERT;
      THROW 50001, @err, 1;
    END CATCH;
    REVERT;
    SET ROWCOUNT 0;
  `);

  // sp_executesql may produce multiple recordsets; the data is in the first one.
  const rows = result.recordset || [];
  const truncated = rows.length > MAX_ROWS;
  const resultRows = truncated ? rows.slice(0, MAX_ROWS) : rows;
  const columns = resultRows.length > 0 ? Object.keys(resultRows[0]) : [];

  return { columns, rows: resultRows, row_count: resultRows.length, truncated };
}

// ---------------------------------------------------------------------------
// Route handler
// ---------------------------------------------------------------------------
export async function POST(request: NextRequest) {
  try {
    const body = await request.json();
    const hasSql = body.sql !== undefined;
    const hasSelect = body.select !== undefined;

    // Exactly one mode must be specified
    if (hasSql && hasSelect) {
      return NextResponse.json(
        { error: "Provide either 'sql' (full query) or 'select' (auto-JOIN mode), not both" },
        { status: 400 },
      );
    }
    if (!hasSql && !hasSelect) {
      return NextResponse.json(
        { error: "Provide 'sql' for full query mode or 'select' for auto-JOIN mode" },
        { status: 400 },
      );
    }

    // ----- Mode 1: Full SQL -----
    if (hasSql) {
      if (typeof body.sql !== "string") {
        return NextResponse.json({ error: "sql must be a string" }, { status: 400 });
      }

      const cleaned = stripSqlComments(body.sql);
      const validation = validateExploreSql(cleaned);
      if (!validation.valid) {
        return NextResponse.json({ error: validation.error }, { status: 400 });
      }

      const result = await executeExploreSql(cleaned);
      return NextResponse.json(result);
    }

    // ----- Mode 2: Auto-JOIN -----
    if (typeof body.select !== "string") {
      return NextResponse.json({ error: "select must be a string" }, { status: 400 });
    }

    const built = buildAutoJoinSql({
      select: stripSqlComments(body.select),
      where: body.where ? stripSqlComments(body.where) : body.where,
      group_by: body.group_by ? stripSqlComments(body.group_by) : body.group_by,
      order_by: body.order_by ? stripSqlComments(body.order_by) : body.order_by,
      limit: body.limit,
    });

    if (!built.valid) {
      return NextResponse.json({ error: built.error }, { status: 400 });
    }

    const result = await executeExploreSql(built.sql!);
    return NextResponse.json({ ...result, generated_sql: built.sql });
  } catch (e) {
    const message = e instanceof Error ? e.message : "Query execution failed";
    return NextResponse.json({ error: message }, { status: 400 });
  }
}
