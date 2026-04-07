import { NextRequest, NextResponse } from "next/server";
import { listDocuments } from "@/lib/queries";
import type { PipelineStatus } from "@/lib/types";
import { PIPELINE_STATUSES } from "@/lib/types";

function normalizeExtensionParam(value: string | null): string | undefined {
  if (!value) return undefined;
  const trimmed = value.trim();
  if (!trimmed) return undefined;
  return trimmed.startsWith(".") ? trimmed.slice(1) : trimmed;
}

export async function GET(request: NextRequest) {
  try {
    const params = request.nextUrl.searchParams;

    const page = Math.max(1, parseInt(params.get("page") || "1", 10));
    const pageSize = Math.min(
      100,
      Math.max(1, parseInt(params.get("pageSize") || "20", 10))
    );
    const sortField = params.get("sortField") || undefined;
    const sortDirection =
      params.get("sortDirection") === "desc" ? "desc" : "asc";
    const search = params.get("search") || undefined;

    const pipelineStatusParam = params.get("pipeline_status");
    const pipeline_status =
      pipelineStatusParam && PIPELINE_STATUSES.includes(pipelineStatusParam as PipelineStatus)
        ? (pipelineStatusParam as PipelineStatus)
        : undefined;

    const extension = normalizeExtensionParam(params.get("extension"));
    const dossier_id = params.get("dossier_id") || undefined;

    const result = await listDocuments({
      page,
      pageSize,
      sortField,
      sortDirection,
      search,
      pipeline_status,
      extension,
      dossier_id,
    });

    return NextResponse.json(result);
  } catch (e) {
    return NextResponse.json(
      { error: e instanceof Error ? e.message : "Unknown error" },
      { status: 500 }
    );
  }
}
