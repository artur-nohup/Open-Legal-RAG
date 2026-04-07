import { NextRequest, NextResponse } from "next/server";
import {
  describeSchema,
  SCHEMA_DETAILS,
  SCHEMA_SCOPES,
  SCHEMA_SUBSETS,
} from "@/lib/schema-describe";

export async function GET(request: NextRequest) {
  try {
    const { searchParams } = request.nextUrl;

    const scope = parseEnum(searchParams.get("scope"), SCHEMA_SCOPES, "scope", "tables");
    const detail = parseEnum(searchParams.get("detail"), SCHEMA_DETAILS, "detail", "names");
    const subset = parseEnum(searchParams.get("subset"), SCHEMA_SUBSETS, "subset", "auto_join");
    const table = emptyToUndefined(searchParams.get("table"));
    const column = emptyToUndefined(searchParams.get("column"));
    const search = emptyToUndefined(searchParams.get("search"));
    const limit = parseLimit(searchParams.get("limit"));

    const result = await describeSchema({
      scope,
      detail,
      subset,
      table,
      column,
      search,
      limit,
    });

    return NextResponse.json(result);
  } catch (error) {
    return NextResponse.json(
      { error: error instanceof Error ? error.message : "Schema introspection failed" },
      { status: 400 }
    );
  }
}

function parseEnum<T extends readonly string[]>(
  raw: string | null,
  values: T,
  label: string,
  fallback: T[number]
): T[number] {
  if (!raw) return fallback;
  if ((values as readonly string[]).includes(raw)) {
    return raw as T[number];
  }
  throw new Error(`${label} must be one of: ${values.join(", ")}`);
}

function parseLimit(raw: string | null): number | undefined {
  if (!raw) return undefined;
  const parsed = Number.parseInt(raw, 10);
  if (!Number.isFinite(parsed)) {
    throw new Error("limit must be an integer");
  }
  return parsed;
}

function emptyToUndefined(value: string | null): string | undefined {
  const trimmed = value?.trim();
  return trimmed ? trimmed : undefined;
}
