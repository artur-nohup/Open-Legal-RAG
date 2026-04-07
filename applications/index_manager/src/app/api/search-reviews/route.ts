import { NextRequest, NextResponse } from "next/server";
import { createSearchSystemReview } from "@/lib/search-review-queries";
import {
  SEARCH_REVIEW_CATEGORIES,
  SEARCH_REVIEW_OUTCOMES,
  SEARCH_REVIEW_SOURCES,
  type SearchReviewCategory,
  type SearchReviewOutcome,
  type SearchReviewSource,
} from "@/lib/types";

function parseOutcome(value: unknown): SearchReviewOutcome | null {
  if (typeof value !== "string") return null;
  return (SEARCH_REVIEW_OUTCOMES as readonly string[]).includes(value)
    ? (value as SearchReviewOutcome)
    : null;
}

function parseSource(value: unknown): SearchReviewSource | null {
  if (value === undefined) return "model";
  if (typeof value !== "string") return null;
  return (SEARCH_REVIEW_SOURCES as readonly string[]).includes(value)
    ? (value as SearchReviewSource)
    : null;
}

function parseTargetIndexes(value: unknown): string[] | null | undefined {
  if (value === undefined) return undefined;
  if (!Array.isArray(value) || value.some((entry) => typeof entry !== "string")) {
    return null;
  }
  if (value.length > 10) {
    return null;
  }
  return value;
}

function parseCategories(value: unknown): SearchReviewCategory[] | null {
  if (!Array.isArray(value) || value.length === 0 || value.length > 5) {
    return null;
  }

  const parsed: SearchReviewCategory[] = [];
  for (const entry of value) {
    if (
      typeof entry !== "string" ||
      !(SEARCH_REVIEW_CATEGORIES as readonly string[]).includes(entry)
    ) {
      return null;
    }
    parsed.push(entry as SearchReviewCategory);
  }

  return parsed;
}

function hasNonEmptyString(value: unknown): boolean {
  return typeof value === "string" && value.trim().length > 0;
}

export async function POST(request: NextRequest) {
  try {
    const body = await request.json();
    const outcome = parseOutcome(body.outcome);
    const source = parseSource(body.source);
    const targetIndexes = parseTargetIndexes(body.target_indexes);
    const categories = parseCategories(body.categories);

    if (!hasNonEmptyString(body.search_goal)) {
      return NextResponse.json({ error: "search_goal is required" }, { status: 400 });
    }
    if (!outcome) {
      return NextResponse.json(
        { error: `outcome must be one of: ${SEARCH_REVIEW_OUTCOMES.join(", ")}` },
        { status: 400 }
      );
    }
    if (targetIndexes === null) {
      return NextResponse.json(
        { error: "target_indexes must be an array of up to 10 strings when provided" },
        { status: 400 }
      );
    }
    if (!categories) {
      return NextResponse.json(
        { error: `categories must contain 1 to 5 of: ${SEARCH_REVIEW_CATEGORIES.join(", ")}` },
        { status: 400 }
      );
    }
    if (!hasNonEmptyString(body.summary)) {
      return NextResponse.json({ error: "summary is required" }, { status: 400 });
    }
    if (!source) {
      return NextResponse.json(
        { error: `source must be one of: ${SEARCH_REVIEW_SOURCES.join(", ")}` },
        { status: 400 }
      );
    }
    if (
      !hasNonEmptyString(body.learnings) &&
      !hasNonEmptyString(body.missing_or_weaknesses) &&
      !hasNonEmptyString(body.suggested_changes) &&
      !hasNonEmptyString(body.remarks)
    ) {
      return NextResponse.json(
        {
          error:
            "At least one of learnings, missing_or_weaknesses, suggested_changes, or remarks is required",
        },
        { status: 400 }
      );
    }
    if (
      body.metadata !== undefined &&
      body.metadata !== null &&
      (typeof body.metadata !== "object" || Array.isArray(body.metadata))
    ) {
      return NextResponse.json(
        { error: "metadata must be an object when provided" },
        { status: 400 }
      );
    }

    const result = await createSearchSystemReview({
      title: hasNonEmptyString(body.title) ? body.title : null,
      search_goal: body.search_goal,
      outcome,
      target_indexes: targetIndexes ?? [],
      categories,
      summary: body.summary,
      learnings: hasNonEmptyString(body.learnings) ? body.learnings : null,
      missing_or_weaknesses: hasNonEmptyString(body.missing_or_weaknesses)
        ? body.missing_or_weaknesses
        : null,
      suggested_changes: hasNonEmptyString(body.suggested_changes)
        ? body.suggested_changes
        : null,
      remarks: hasNonEmptyString(body.remarks) ? body.remarks : null,
      metadata: (body.metadata as Record<string, unknown> | null | undefined) ?? null,
      source,
    });

    return NextResponse.json(result, { status: 201 });
  } catch (error) {
    const message = error instanceof Error ? error.message : "Unknown error";
    const status =
      message.includes("required") ||
      message.includes("must be") ||
      message.includes("must contain") ||
      message.includes("at least one") ||
      message.includes("at most") ||
      message.includes("or fewer")
        ? 400
        : 500;
    return NextResponse.json({ error: message }, { status });
  }
}
