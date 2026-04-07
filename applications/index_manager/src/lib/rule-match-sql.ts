import { stripSqlComments, isSelectLikeSql } from "./sql-validation";

export function assertSelectMatchSql(matchSql: string): void {
  if (!isSelectLikeSql(matchSql)) {
    throw new Error("match_sql must start with SELECT or WITH");
  }
}

export function normalizeMatchSqlForExecution(matchSql: string): string {
  const normalized = stripSqlComments(matchSql).trim();
  assertSelectMatchSql(normalized);
  return normalized;
}

export function getLegacyRuleError(): string {
  return "This rule is still in legacy_where mode and requires manual migration before it can run.";
}
