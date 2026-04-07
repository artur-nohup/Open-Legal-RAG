import { z } from "zod";
import type { Client } from "@elastic/elasticsearch";
import { isProtectedMetadataField } from "../protected-fields.js";

export const discoverIndexDescription =
  "Discover available Elasticsearch indices and their field schemas for filtering/searching. Use 'list' to see all indices, then 'describe' to learn filterable fields, facet values, and numeric/date bounds for a specific index.";

export const discoverIndexSchema = z.object({
  action: z.enum(["list", "describe"]).describe("'list' to see all indices, 'describe' for a specific index's schema"),
  index: z.string().optional().describe("Index name (required for 'describe')"),
});

type Args = z.infer<typeof discoverIndexSchema>;

const EXCLUDE_FIELDS = new Set([
  "content",
  "content_with_context",
  "content_vector",
  "row_key",
  "chunk_index",
  "breadcrumb",
  "hierarchy_path",
  "dossier_id",
  "dossier_name",
  "dossier_reference",
]);

type FilterComponentType =
  | "checkbox-list"
  | "searchable-list"
  | "numeric-range"
  | "date-range"
  | "boolean-toggle";

function mapFieldType(esType: string | undefined): FilterComponentType | null {
  switch (esType) {
    case "keyword":
      return "checkbox-list";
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
      return null;
  }
}

export async function discoverIndex(client: Client, args: Args) {
  if (args.action === "list") {
    const catResponse = await client.cat.indices({ format: "json" });

    const indices = (catResponse as Array<Record<string, string>>)
      .filter((idx) => !idx.index?.startsWith("."))
      .map((idx) => ({
        name: idx.index ?? "",
        docsCount: parseInt(idx["docs.count"] ?? "0", 10),
        storeSize: idx["store.size"] ?? "0b",
        health: idx.health ?? "unknown",
      }))
      .sort((a, b) => a.name.localeCompare(b.name));

    return {
      content: [{ type: "text" as const, text: JSON.stringify({ indices }, null, 2) }],
    };
  }

  // describe
  if (!args.index) {
    return {
      content: [{ type: "text" as const, text: "Error: 'index' is required for 'describe'" }],
      isError: true,
    };
  }

  const indexName = args.index;
  const mappingResponse = await client.indices.getMapping({ index: indexName });
  const indexMapping = mappingResponse[indexName];

  if (!indexMapping?.mappings?.properties) {
    return {
      content: [{ type: "text" as const, text: JSON.stringify({ fields: [], message: "No properties found" }) }],
    };
  }

  const properties = indexMapping.mappings.properties as Record<string, { type?: string }>;

  interface FieldInfo {
    field: string;
    type: string;
    filterType: FilterComponentType;
    bounds?: { min: number; max: number } | { minDate: string; maxDate: string };
    values?: { value: string; count: number }[];
  }

  const fields: FieldInfo[] = [];
  const textFields: string[] = [];
  const keywordFields: string[] = [];
  const rangeFields: string[] = [];

  for (const [field, mapping] of Object.entries(properties)) {
    if (EXCLUDE_FIELDS.has(field) || isProtectedMetadataField(field)) continue;

    const esType = mapping.type;
    if (esType === "text") {
      textFields.push(field);
      continue;
    }

    const filterType = mapFieldType(esType);
    if (!filterType) continue;

    if (filterType === "checkbox-list") keywordFields.push(field);
    if (filterType === "numeric-range" || filterType === "date-range") rangeFields.push(field);

    fields.push({ field, type: esType ?? "unknown", filterType });
  }

  // Cardinality check for keyword fields → checkbox-list vs searchable-list
  if (keywordFields.length > 0) {
    const cardAggs: Record<string, { cardinality: { field: string } }> = {};
    for (const f of keywordFields) {
      cardAggs[`card_${f}`] = { cardinality: { field: f } };
    }

    const cardResp = await client.search({ index: indexName, size: 0, aggs: cardAggs });
    const aggs = cardResp.aggregations as Record<string, { value: number }> | undefined;

    if (aggs) {
      for (const fi of fields) {
        if (fi.filterType !== "checkbox-list") continue;
        const card = aggs[`card_${fi.field}`]?.value ?? 0;
        if (card > 20) fi.filterType = "searchable-list";
      }
    }
  }

  // Stats for numeric/date fields
  if (rangeFields.length > 0) {
    const statsAggs: Record<string, { stats: { field: string } }> = {};
    for (const f of rangeFields) {
      statsAggs[`stats_${f}`] = { stats: { field: f } };
    }

    const statsResp = await client.search({ index: indexName, size: 0, aggs: statsAggs });
    const statsAgg = statsResp.aggregations as
      | Record<string, { min: number | null; max: number | null; min_as_string?: string; max_as_string?: string }>
      | undefined;

    if (statsAgg) {
      for (const fi of fields) {
        const stats = statsAgg[`stats_${fi.field}`];
        if (!stats || stats.min === null || stats.max === null) continue;

        if (fi.filterType === "date-range") {
          fi.bounds = {
            minDate: stats.min_as_string ?? new Date(stats.min).toISOString().slice(0, 10),
            maxDate: stats.max_as_string ?? new Date(stats.max).toISOString().slice(0, 10),
          };
        } else if (fi.filterType === "numeric-range") {
          fi.bounds = { min: stats.min, max: stats.max };
        }
      }
    }
  }

  // Terms aggregation for keyword fields (facet values)
  if (keywordFields.length > 0) {
    const termsAggs: Record<string, { terms: { field: string; size: number } }> = {};
    for (const f of keywordFields) {
      termsAggs[`terms_${f}`] = { terms: { field: f, size: 50 } };
    }

    const termsResp = await client.search({ index: indexName, size: 0, aggs: termsAggs });
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const termsAgg = termsResp.aggregations as Record<string, { buckets: any[] }> | undefined;

    if (termsAgg) {
      for (const fi of fields) {
        if (fi.filterType !== "checkbox-list" && fi.filterType !== "searchable-list") continue;
        const buckets = termsAgg[`terms_${fi.field}`]?.buckets;
        if (buckets) {
          // eslint-disable-next-line @typescript-eslint/no-explicit-any
          fi.values = buckets.map((b: any) => ({ value: String(b.key), count: b.doc_count }));
        }
      }
    }
  }

  return {
    content: [
      {
        type: "text" as const,
        text: JSON.stringify({ index: indexName, fields, textFields }, null, 2),
      },
    ],
  };
}
