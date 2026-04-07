import { NextRequest, NextResponse } from "next/server";
import { getEsClient } from "@/lib/es-client";

const EXCLUDE_FIELDS = new Set([
  "content",
  "content_with_context",
  "content_vector",
  "row_key",
  "chunk_index",
  "breadcrumb",
  "hierarchy_path",
]);

type FilterComponentType =
  | "checkbox-list"
  | "searchable-list"
  | "numeric-range"
  | "date-range"
  | "boolean-toggle";

interface FilterConfig {
  field: string;
  label: string;
  type: FilterComponentType;
  bounds?: { min: number; max: number } | { minDate: string; maxDate: string };
}

function fieldToLabel(field: string): string {
  return field
    .replace(/_/g, " ")
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

type EsFieldType = string | undefined;

function mapFieldType(
  esType: EsFieldType
): FilterComponentType | null {
  switch (esType) {
    case "keyword":
      return "checkbox-list"; // refined to searchable-list by cardinality check
    case "date":
      return "date-range";
    case "integer":
    case "long":
    case "float":
    case "double":
    case "half_float":
    case "scaled_float":
      return "numeric-range";
    case "boolean":
      return "boolean-toggle";
    default:
      return null; // text, dense_vector, etc. — skip
  }
}

export async function GET(
  _request: NextRequest,
  { params }: { params: Promise<{ indexName: string }> }
) {
  const { indexName } = await params;

  try {
    const client = getEsClient();

    const mappingResponse = await client.indices.getMapping({
      index: indexName,
    });

    const indexMapping = mappingResponse[indexName];
    if (!indexMapping?.mappings?.properties) {
      return NextResponse.json({ filters: [], textFields: [] });
    }

    const properties = indexMapping.mappings.properties as Record<
      string,
      { type?: string }
    >;

    const filters: FilterConfig[] = [];
    const textFields: string[] = [];
    const keywordFields: string[] = [];

    for (const [field, mapping] of Object.entries(properties)) {
      if (EXCLUDE_FIELDS.has(field)) continue;

      const esType = mapping.type;
      if (esType === "text") {
        textFields.push(field);
        continue;
      }

      const filterType = mapFieldType(esType);
      if (!filterType) continue;

      if (filterType === "checkbox-list") {
        keywordFields.push(field);
      }

      filters.push({
        field,
        label: fieldToLabel(field),
        type: filterType,
      });
    }

    // For keyword fields, check cardinality to decide checkbox-list vs searchable-list
    if (keywordFields.length > 0) {
      const aggs: Record<string, { cardinality: { field: string } }> = {};
      for (const field of keywordFields) {
        aggs[`card_${field}`] = { cardinality: { field } };
      }

      const cardResponse = await client.search({
        index: indexName,
        size: 0,
        aggs,
      });

      const aggregations = cardResponse.aggregations as
        | Record<string, { value: number }>
        | undefined;

      if (aggregations) {
        for (const filter of filters) {
          if (filter.type !== "checkbox-list") continue;
          const card = aggregations[`card_${filter.field}`]?.value ?? 0;
          if (card > 20) {
            filter.type = "searchable-list";
          }
        }
      }
    }

    // For numeric and date fields, fetch min/max bounds
    const rangeFields = filters.filter(
      (f) => f.type === "numeric-range" || f.type === "date-range"
    );
    if (rangeFields.length > 0) {
      const statsAggs: Record<string, { stats: { field: string } }> = {};
      for (const f of rangeFields) {
        statsAggs[`stats_${f.field}`] = { stats: { field: f.field } };
      }

      const statsResponse = await client.search({
        index: indexName,
        size: 0,
        aggs: statsAggs,
      });

      const statsAggregations = statsResponse.aggregations as
        | Record<string, { min: number | null; max: number | null; min_as_string?: string; max_as_string?: string }>
        | undefined;

      if (statsAggregations) {
        for (const filter of rangeFields) {
          const stats = statsAggregations[`stats_${filter.field}`];
          if (!stats || stats.min === null || stats.max === null) continue;

          if (filter.type === "date-range") {
            // ES stats on date fields returns epoch millis; use the _as_string variants
            const minDate = stats.min_as_string ?? new Date(stats.min).toISOString().slice(0, 10);
            const maxDate = stats.max_as_string ?? new Date(stats.max).toISOString().slice(0, 10);
            filter.bounds = { minDate, maxDate };
          } else {
            filter.bounds = { min: stats.min, max: stats.max };
          }
        }
      }
    }

    return NextResponse.json({ filters, textFields });
  } catch (err) {
    console.error("Failed to get mapping:", err);
    return NextResponse.json(
      { error: "Failed to get mapping", details: String(err) },
      { status: 500 }
    );
  }
}
