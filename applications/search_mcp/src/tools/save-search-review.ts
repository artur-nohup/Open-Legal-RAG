import { z } from "zod";

type SearchReviewApiClient = {
  post<T = unknown>(path: string, body?: unknown): Promise<T>;
};

const SEARCH_REVIEW_OUTCOMES = [
  "found",
  "partially_found",
  "not_found",
  "blocked",
  "inconclusive",
] as const;

export const SEARCH_REVIEW_CATEGORIES = [
  "coverage",
  "ranking",
  "filtering",
  "chunking",
  "metadata",
  "index_selection",
  "freshness",
  "quality",
  "other",
] as const;

type Args = z.infer<typeof saveSearchReviewSchema>;

export const saveSearchReviewDescription =
  "Save a quick system-level review of the search setup and any durable learnings. Use this for index coverage gaps, missing content, ranking or filtering issues, successful retrieval patterns, and other operational remarks that should improve the search system over time. Do not use it to store document content or content-only notes.";

export const saveSearchReviewBaseSchema = z.object({
  title: z
    .string()
    .min(1)
    .optional()
    .describe("Optional short title. If omitted, a concise title is generated automatically."),
  search_goal: z
    .string()
    .min(1)
    .describe("What the model was trying to find, validate, or learn from the search process."),
  outcome: z
    .enum(SEARCH_REVIEW_OUTCOMES)
    .describe("Whether the search goal was found, partially found, missing, blocked, or still unclear."),
  target_indexes: z
    .array(z.string().min(1))
    .max(10)
    .optional()
    .describe("Optional Elasticsearch indices that this review applies to."),
  categories: z
    .array(z.enum(SEARCH_REVIEW_CATEGORIES))
    .min(1)
    .max(5)
    .describe("Which system areas this review is about."),
  summary: z
    .string()
    .min(1)
    .describe("Short system-level review of what happened."),
  learnings: z
    .string()
    .optional()
    .describe("Durable learnings or observations worth saving for future searches."),
  missing_or_weaknesses: z
    .string()
    .optional()
    .describe("What looked missing, weak, hard to retrieve, or otherwise incomplete."),
  suggested_changes: z
    .string()
    .optional()
    .describe(
      "Optional improvement suggestions such as adding content, re-indexing, adjusting metadata, ranking, chunking, or filters."
    ),
  remarks: z
    .string()
    .optional()
    .describe("Any extra operational remarks worth saving."),
  metadata: z
    .record(z.unknown())
    .optional()
    .describe("Optional structured context such as query text, filters used, or result counts."),
});

export const saveSearchReviewSchema = saveSearchReviewBaseSchema.superRefine((value, ctx) => {
  const hasDetail = [
    value.learnings,
    value.missing_or_weaknesses,
    value.suggested_changes,
    value.remarks,
  ].some((entry) => normalizeOptionalString(entry) !== null);

  if (!hasDetail) {
    ctx.addIssue({
      code: z.ZodIssueCode.custom,
      path: ["learnings"],
      message:
        "include at least one of learnings, missing_or_weaknesses, suggested_changes, or remarks",
    });
  }
});

export async function saveSearchReview(client: SearchReviewApiClient, args: Args) {
  const payload = buildPayload(args);
  const result = await client.post("/api/search-reviews", payload);

  return {
    content: [{ type: "text" as const, text: JSON.stringify(result, null, 2) }],
  };
}

export const searchReviewInternals = {
  buildPayload,
  buildGeneratedTitle,
};

function buildPayload(args: Args) {
  const title = normalizeOptionalString(args.title) ?? buildGeneratedTitle(args);

  return {
    title,
    search_goal: normalizeRequiredString(args.search_goal),
    outcome: args.outcome,
    target_indexes: normalizeIndexes(args.target_indexes),
    categories: normalizeCategories(args.categories),
    summary: normalizeRequiredString(args.summary),
    learnings: normalizeOptionalString(args.learnings),
    missing_or_weaknesses: normalizeOptionalString(args.missing_or_weaknesses),
    suggested_changes: normalizeOptionalString(args.suggested_changes),
    remarks: normalizeOptionalString(args.remarks),
    metadata: normalizeMetadata(args.metadata),
    source: "model",
  };
}

function buildGeneratedTitle(args: Args): string {
  const summary = normalizeOptionalString(args.summary) ?? normalizeRequiredString(args.search_goal);
  const indexes = normalizeIndexes(args.target_indexes);
  const suffix =
    indexes.length === 0
      ? ""
      : indexes.length <= 2
        ? ` (${indexes.join(", ")})`
        : ` (${indexes.slice(0, 2).join(", ")} +${indexes.length - 2})`;

  return truncateTitle(`${humanizeOutcome(args.outcome)}: ${summary}${suffix}`);
}

function normalizeIndexes(values: string[] | undefined): string[] {
  if (!values) return [];
  const seen = new Set<string>();
  const normalized: string[] = [];

  for (const value of values) {
    const trimmed = normalizeOptionalString(value);
    if (!trimmed || seen.has(trimmed)) continue;
    seen.add(trimmed);
    normalized.push(trimmed);
  }

  return normalized;
}

function normalizeCategories(values: readonly string[]): string[] {
  return [...new Set(values)];
}

function normalizeMetadata(value: Record<string, unknown> | undefined): Record<string, unknown> | null {
  if (!value || Object.keys(value).length === 0) return null;
  return value;
}

function normalizeRequiredString(value: string): string {
  return value.trim();
}

function normalizeOptionalString(value: string | undefined): string | null {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  return trimmed ? trimmed : null;
}

function humanizeOutcome(value: Args["outcome"]): string {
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

function truncateTitle(value: string): string {
  return value.length <= 200 ? value : `${value.slice(0, 197)}...`;
}
