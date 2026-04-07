import { getPool, sql } from "./db";
import {
  SEARCH_REVIEW_CATEGORIES,
  SEARCH_REVIEW_OUTCOMES,
  SEARCH_REVIEW_SOURCES,
  type SearchReviewCategory,
  type SearchReviewOutcome,
  type SearchReviewSource,
  type SearchSystemReviewEntry,
} from "./types";

type CreateSearchSystemReviewInput = {
  title?: string | null;
  search_goal: string;
  outcome: SearchReviewOutcome;
  target_indexes?: string[];
  categories: SearchReviewCategory[];
  summary: string;
  learnings?: string | null;
  missing_or_weaknesses?: string | null;
  suggested_changes?: string | null;
  remarks?: string | null;
  metadata?: Record<string, unknown> | null;
  source?: SearchReviewSource;
};

export async function createSearchSystemReview(
  input: CreateSearchSystemReviewInput
): Promise<SearchSystemReviewEntry> {
  const searchGoal = normalizeRequiredString(input.search_goal, "search_goal");
  const outcome = normalizeOutcome(input.outcome);
  const targetIndexes = normalizeStringArray(input.target_indexes, 10, "target_indexes");
  const categories = normalizeCategories(input.categories);
  const summary = normalizeRequiredString(input.summary, "summary");
  const learnings = normalizeOptionalString(input.learnings);
  const missingOrWeaknesses = normalizeOptionalString(input.missing_or_weaknesses);
  const suggestedChanges = normalizeOptionalString(input.suggested_changes);
  const remarks = normalizeOptionalString(input.remarks);
  const metadata = normalizeMetadata(input.metadata);
  const source = normalizeSource(input.source);

  if (!learnings && !missingOrWeaknesses && !suggestedChanges && !remarks) {
    throw new Error(
      "At least one of learnings, missing_or_weaknesses, suggested_changes, or remarks is required"
    );
  }

  const title =
    normalizeOptionalTitle(input.title) ??
    buildGeneratedTitle(outcome, summary, targetIndexes);

  const pool = await getPool();
  const request = pool.request();
  request.input("title", sql.NVarChar(200), title);
  request.input("search_goal", sql.NVarChar, searchGoal);
  request.input("outcome", sql.NVarChar(30), outcome);
  request.input("primary_target_index", sql.NVarChar(255), targetIndexes[0] ?? null);
  request.input("target_indexes_json", sql.NVarChar, JSON.stringify(targetIndexes));
  request.input("categories_json", sql.NVarChar, JSON.stringify(categories));
  request.input("summary", sql.NVarChar, summary);
  request.input("learnings", sql.NVarChar, learnings);
  request.input("missing_or_weaknesses", sql.NVarChar, missingOrWeaknesses);
  request.input("suggested_changes", sql.NVarChar, suggestedChanges);
  request.input("remarks", sql.NVarChar, remarks);
  request.input("metadata_json", sql.NVarChar, metadata ? JSON.stringify(metadata) : null);
  request.input("source", sql.NVarChar(20), source);

  const result = await request.query(`
    INSERT INTO search_system_reviews (
      title,
      search_goal,
      outcome,
      primary_target_index,
      target_indexes_json,
      categories_json,
      summary,
      learnings,
      missing_or_weaknesses,
      suggested_changes,
      remarks,
      metadata_json,
      source
    )
    OUTPUT
      INSERTED.review_id,
      INSERTED.title,
      INSERTED.search_goal,
      INSERTED.outcome,
      INSERTED.primary_target_index,
      INSERTED.target_indexes_json,
      INSERTED.categories_json,
      INSERTED.summary,
      INSERTED.learnings,
      INSERTED.missing_or_weaknesses,
      INSERTED.suggested_changes,
      INSERTED.remarks,
      INSERTED.metadata_json,
      INSERTED.source,
      INSERTED.created_at,
      INSERTED.updated_at
    VALUES (
      @title,
      @search_goal,
      @outcome,
      @primary_target_index,
      @target_indexes_json,
      @categories_json,
      @summary,
      @learnings,
      @missing_or_weaknesses,
      @suggested_changes,
      @remarks,
      @metadata_json,
      @source
    )
  `);

  return rowToSearchSystemReviewEntry(result.recordset[0] as Record<string, unknown>);
}

function rowToSearchSystemReviewEntry(row: Record<string, unknown>): SearchSystemReviewEntry {
  return {
    id: Number(row.review_id),
    title: String(row.title ?? ""),
    search_goal: String(row.search_goal ?? ""),
    outcome: String(row.outcome ?? "") as SearchReviewOutcome,
    primary_target_index: row.primary_target_index ? String(row.primary_target_index) : null,
    target_indexes: parseJsonArray(row.target_indexes_json),
    categories: parseJsonArray(row.categories_json) as SearchReviewCategory[],
    summary: String(row.summary ?? ""),
    learnings: row.learnings ? String(row.learnings) : null,
    missing_or_weaknesses: row.missing_or_weaknesses ? String(row.missing_or_weaknesses) : null,
    suggested_changes: row.suggested_changes ? String(row.suggested_changes) : null,
    remarks: row.remarks ? String(row.remarks) : null,
    metadata: parseJsonObject(row.metadata_json),
    source: String(row.source ?? "model") as SearchReviewSource,
    created_at: row.created_at instanceof Date ? row.created_at.toISOString() : String(row.created_at),
    updated_at: row.updated_at instanceof Date ? row.updated_at.toISOString() : String(row.updated_at),
  };
}

function normalizeRequiredString(value: string, fieldName: string): string {
  if (typeof value !== "string") {
    throw new Error(`${fieldName} is required`);
  }

  const trimmed = value.trim();
  if (!trimmed) {
    throw new Error(`${fieldName} is required`);
  }

  return trimmed;
}

function normalizeOptionalString(value: string | null | undefined): string | null {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  return trimmed ? trimmed : null;
}

function normalizeOptionalTitle(value: string | null | undefined): string | null {
  const trimmed = normalizeOptionalString(value);
  if (!trimmed) return null;
  if (trimmed.length > 200) {
    throw new Error("title must be 200 characters or fewer");
  }
  return trimmed;
}

function normalizeOutcome(value: SearchReviewOutcome): SearchReviewOutcome {
  if (!(SEARCH_REVIEW_OUTCOMES as readonly string[]).includes(value)) {
    throw new Error(`outcome must be one of: ${SEARCH_REVIEW_OUTCOMES.join(", ")}`);
  }
  return value;
}

function normalizeSource(value: SearchReviewSource | undefined): SearchReviewSource {
  if (!value) return "model";
  if (!(SEARCH_REVIEW_SOURCES as readonly string[]).includes(value)) {
    throw new Error(`source must be one of: ${SEARCH_REVIEW_SOURCES.join(", ")}`);
  }
  return value;
}

function normalizeStringArray(
  values: string[] | undefined,
  maxLength: number,
  fieldName: string
): string[] {
  if (!values) return [];
  if (!Array.isArray(values)) {
    throw new Error(`${fieldName} must be an array of strings`);
  }

  const seen = new Set<string>();
  const normalized: string[] = [];

  for (const value of values) {
    if (typeof value !== "string") {
      throw new Error(`${fieldName} must be an array of strings`);
    }

    const trimmed = value.trim();
    if (!trimmed || seen.has(trimmed)) continue;
    seen.add(trimmed);
    normalized.push(trimmed);
  }

  if (normalized.length > maxLength) {
    throw new Error(`${fieldName} can contain at most ${maxLength} entries`);
  }

  return normalized;
}

function normalizeCategories(values: SearchReviewCategory[]): SearchReviewCategory[] {
  if (!Array.isArray(values)) {
    throw new Error("categories must be an array");
  }

  const seen = new Set<SearchReviewCategory>();
  const normalized: SearchReviewCategory[] = [];

  for (const value of values) {
    if (
      typeof value !== "string" ||
      !(SEARCH_REVIEW_CATEGORIES as readonly string[]).includes(value)
    ) {
      throw new Error(
        `categories must contain only: ${SEARCH_REVIEW_CATEGORIES.join(", ")}`
      );
    }

    if (seen.has(value)) continue;
    seen.add(value);
    normalized.push(value);
  }

  if (normalized.length === 0) {
    throw new Error("categories must contain at least one value");
  }
  if (normalized.length > 5) {
    throw new Error("categories can contain at most 5 values");
  }

  return normalized;
}

function normalizeMetadata(
  value: Record<string, unknown> | null | undefined
): Record<string, unknown> | null {
  if (!value || Object.keys(value).length === 0) return null;
  return value;
}

function parseJsonArray(value: unknown): string[] {
  if (typeof value !== "string" || !value) return [];

  try {
    const parsed = JSON.parse(value);
    return Array.isArray(parsed)
      ? parsed.filter((entry): entry is string => typeof entry === "string")
      : [];
  } catch {
    return [];
  }
}

function parseJsonObject(value: unknown): Record<string, unknown> | null {
  if (typeof value !== "string" || !value) return null;

  try {
    const parsed = JSON.parse(value);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return null;
    return parsed as Record<string, unknown>;
  } catch {
    return null;
  }
}

function buildGeneratedTitle(
  outcome: SearchReviewOutcome,
  summary: string,
  targetIndexes: string[]
): string {
  const suffix =
    targetIndexes.length === 0
      ? ""
      : targetIndexes.length <= 2
        ? ` (${targetIndexes.join(", ")})`
        : ` (${targetIndexes.slice(0, 2).join(", ")} +${targetIndexes.length - 2})`;

  const value = `${humanizeOutcome(outcome)}: ${summary}${suffix}`;
  return value.length <= 200 ? value : `${value.slice(0, 197)}...`;
}

function humanizeOutcome(value: SearchReviewOutcome): string {
  switch (value) {
    case "found":
      return "Found";
    case "partially_found":
      return "Partially found";
    case "not_found":
      return "Not found";
    case "blocked":
      return "Blocked";
    case "inconclusive":
      return "Inconclusive";
  }
}
