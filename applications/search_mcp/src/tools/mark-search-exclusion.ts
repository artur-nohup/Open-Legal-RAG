import { z } from "zod";

type ExclusionApiClient = {
  post<T = unknown>(path: string, body?: unknown): Promise<T>;
};

type Args = z.infer<typeof markSearchExclusionSchema>;

export const markSearchExclusionDescription =
  "Mark a whole document or a specific chunk as low quality or irrelevant for search within a specific Elasticsearch index. This stores the exclusion in SQL, marks the document as problematic in SQL, and removes the targeted content from Elasticsearch. Use only when the user explicitly directed that judgement.";

export const markSearchExclusionBaseSchema = z.object({
  scope: z
    .enum(["document", "chunk"])
    .describe("'document' excludes the whole document from search. 'chunk' excludes one clause/chunk from search."),
  doc_id: z.string().describe("Document row_key from the search result"),
  reason_kind: z
    .enum(["low_quality", "irrelevant"])
    .describe("Why this content should be removed from search."),
  reason: z.string().min(1).describe("Short explanation of why the content is excluded."),
  user_directed: z
    .boolean()
    .default(false)
    .describe("Must be true because search exclusions require explicit user direction."),
  chunk_index: z
    .number()
    .int()
    .min(0)
    .optional()
    .describe("Required when scope='chunk'."),
  hierarchy_path_snapshot: z
    .string()
    .optional()
    .describe("Optional hierarchy_path saved for audit/debug when excluding a chunk."),
  query_text: z
    .string()
    .optional()
    .describe("The user question or search query that led to the exclusion."),
  source_index: z
    .string()
    .optional()
    .describe("Required Elasticsearch index name to scope the exclusion and delete from immediately."),
  metadata: z
    .record(z.unknown())
    .optional()
    .describe("Optional structured context such as filename, breadcrumb, or score."),
});

export const markSearchExclusionSchema = markSearchExclusionBaseSchema.superRefine((value, ctx) => {
  if (!value.user_directed) {
    ctx.addIssue({
      code: z.ZodIssueCode.custom,
      path: ["user_directed"],
      message: "search exclusions require explicit user direction",
    });
  }

  if (value.scope === "chunk" && value.chunk_index === undefined) {
    ctx.addIssue({
      code: z.ZodIssueCode.custom,
      path: ["chunk_index"],
      message: "chunk_index is required when scope='chunk'",
    });
  }

  if (normalizeOptionalString(value.source_index) === null) {
    ctx.addIssue({
      code: z.ZodIssueCode.custom,
      path: ["source_index"],
      message: "source_index is required",
    });
  }
});

export async function markSearchExclusion(client: ExclusionApiClient, args: Args) {
  const payload = buildPayload(args);
  const result = await client.post("/api/search-exclusions", payload);

  return {
    content: [{ type: "text" as const, text: JSON.stringify(result, null, 2) }],
  };
}

export const exclusionInternals = {
  buildPayload,
};

function buildPayload(args: Args) {
  return {
    row_key: args.doc_id,
    scope: args.scope,
    reason_kind: args.reason_kind,
    reason: args.reason.trim(),
    user_directed: args.user_directed,
    chunk_index: args.scope === "chunk" ? args.chunk_index ?? null : null,
    hierarchy_path_snapshot: normalizeOptionalString(args.hierarchy_path_snapshot),
    query_text: normalizeOptionalString(args.query_text),
    source_index: normalizeOptionalString(args.source_index),
    metadata: args.metadata ?? null,
  };
}

function normalizeOptionalString(value: string | undefined): string | null {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  return trimmed ? trimmed : null;
}
