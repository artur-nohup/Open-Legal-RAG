import { NextRequest, NextResponse } from "next/server";
import { createSearchExclusion } from "@/lib/search-exclusion-queries";
import {
  SEARCH_EXCLUSION_REASON_KINDS,
  SEARCH_EXCLUSION_SCOPES,
  type SearchExclusionReasonKind,
  type SearchExclusionScope,
} from "@/lib/types";

function parseScope(value: unknown): SearchExclusionScope | null {
  if (typeof value !== "string") return null;
  return (SEARCH_EXCLUSION_SCOPES as readonly string[]).includes(value)
    ? (value as SearchExclusionScope)
    : null;
}

function parseReasonKind(value: unknown): SearchExclusionReasonKind | null {
  if (typeof value !== "string") return null;
  return (SEARCH_EXCLUSION_REASON_KINDS as readonly string[]).includes(value)
    ? (value as SearchExclusionReasonKind)
    : null;
}

function parseChunkIndex(value: unknown): number | null | undefined {
  if (value === undefined) return undefined;
  if (value === null) return null;
  if (!Number.isInteger(value) || Number(value) < 0) return undefined;
  return Number(value);
}

export async function POST(request: NextRequest) {
  try {
    const body = await request.json();
    const scope = parseScope(body.scope);
    const reasonKind = parseReasonKind(body.reason_kind);
    const chunkIndex = parseChunkIndex(body.chunk_index);

    if (!scope) {
      return NextResponse.json(
        { error: `scope must be one of: ${SEARCH_EXCLUSION_SCOPES.join(", ")}` },
        { status: 400 }
      );
    }
    if (!reasonKind) {
      return NextResponse.json(
        { error: `reason_kind must be one of: ${SEARCH_EXCLUSION_REASON_KINDS.join(", ")}` },
        { status: 400 }
      );
    }
    if (!body.row_key || typeof body.row_key !== "string") {
      return NextResponse.json({ error: "row_key is required" }, { status: 400 });
    }
    if (!body.reason || typeof body.reason !== "string") {
      return NextResponse.json({ error: "reason is required" }, { status: 400 });
    }
    if (!body.source_index || typeof body.source_index !== "string" || !body.source_index.trim()) {
      return NextResponse.json({ error: "source_index is required" }, { status: 400 });
    }
    if (body.user_directed !== true) {
      return NextResponse.json(
        { error: "search exclusions require explicit user direction" },
        { status: 400 }
      );
    }
    if (scope === "chunk" && (chunkIndex === undefined || chunkIndex === null)) {
      return NextResponse.json(
        { error: "chunk_index is required for chunk exclusions" },
        { status: 400 }
      );
    }
    if (body.chunk_index !== undefined && chunkIndex === undefined) {
      return NextResponse.json(
        { error: "chunk_index must be a non-negative integer" },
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

    const result = await createSearchExclusion({
      row_key: body.row_key,
      scope,
      reason_kind: reasonKind,
      reason: body.reason,
      chunk_index: chunkIndex ?? null,
      hierarchy_path_snapshot:
        typeof body.hierarchy_path_snapshot === "string"
          ? body.hierarchy_path_snapshot
          : null,
      query_text: typeof body.query_text === "string" ? body.query_text : null,
      source_index: typeof body.source_index === "string" ? body.source_index : null,
      metadata: body.metadata as Record<string, unknown> | null | undefined,
      source: "user",
    });

    return NextResponse.json(result, { status: 201 });
  } catch (error) {
    const message = error instanceof Error ? error.message : "Unknown error";
    const status = message.includes("was not found") ? 404 : 500;
    return NextResponse.json({ error: message }, { status });
  }
}
