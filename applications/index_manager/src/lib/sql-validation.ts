export interface SqlValidationResult {
  valid: boolean;
  error?: string;
}

// Rule SQL is SELECT-first. INTO is blocked, which correctly prevents
// SELECT INTO while still allowing server-side INSERT INTO ... EXEC wrappers.
// Full-Text Search functions are allowed: CONTAINS, FREETEXT,
// CONTAINSTABLE, FREETEXTTABLE, NEAR, FORMSOF.
//
// SQL comments (-- and /* */) are stripped before validation so they do not
// need special handling in the forbidden-pattern checks.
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

/** Strip SQL comments so they don't trigger forbidden-pattern checks.
 *  Comments are preserved in stored match_sql for readability. */
export function stripSqlComments(sql: string): string {
  return sql
    .replace(/\/\*[\s\S]*?\*\//g, "") // block comments
    .replace(/--[^\n]*/g, ""); // line comments
}

export function isSelectLikeSql(ruleSql: string): boolean {
  const cleaned = stripSqlComments(ruleSql).trimStart().toUpperCase();
  return cleaned.startsWith("SELECT") || cleaned.startsWith("WITH");
}

export function validateMatchSqlClient(matchSql: string): SqlValidationResult {
  if (!matchSql || !matchSql.trim()) {
    return { valid: false, error: "match_sql cannot be empty" };
  }

  const cleaned = stripSqlComments(matchSql);

  if (!isSelectLikeSql(cleaned)) {
    return { valid: false, error: "match_sql must start with SELECT or WITH" };
  }

  for (const [pattern, message] of FORBIDDEN_PATTERNS) {
    if (pattern.test(cleaned)) {
      pattern.lastIndex = 0;
      return { valid: false, error: message };
    }
  }

  return { valid: true };
}

// Backward-compatible alias while the app finishes migrating off the old name.
export const validateWhereSqlClient = validateMatchSqlClient;
