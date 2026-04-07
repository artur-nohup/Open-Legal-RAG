import { NextRequest, NextResponse } from "next/server";
import { getEsClient } from "@/lib/es-client";

const INDEX_NAME = process.env.ES_INDEX_NAME || "nda_documents_hq_d1536";

export async function GET(
  request: NextRequest,
  { params }: { params: Promise<{ docId: string }> }
) {
  const { docId } = await params;
  const client = getEsClient();
  const indexName =
    request.nextUrl.searchParams.get("index") || INDEX_NAME;

  try {
    const esResponse = await client.search({
      index: indexName,
      size: 10000,
      query: {
        term: { row_key: docId },
      },
      sort: [{ chunk_index: { order: "asc" } }],
    });

    const hits = esResponse.hits.hits;

    if (hits.length === 0) {
      return NextResponse.json(
        { error: `Document '${docId}' not found` },
        { status: 404 }
      );
    }

    const chunks = hits.map((hit) => {
      const src = hit._source as Record<string, unknown>;
      const hierarchyPath = (src.hierarchy_path as string) ?? "";

      return {
        content: (src.content as string) ?? "",
        start_line: 0,
        end_line: 0,
        depth: hierarchyPath ? hierarchyPath.split(".").length : 0,
        hierarchy_path: hierarchyPath,
        chunk_type: (src.chunk_type as string) ?? null,
        chunk_index: (src.chunk_index as number) ?? 0,
        heading_line_count: (src.heading_line_count as number) ?? 0,
        is_synthetic: false,
        content_source: "stored" as const,
        rule_type: null,
        pattern_used: null,
      };
    });

    return NextResponse.json({
      doc_id: docId,
      index_name: indexName,
      total_chunks: chunks.length,
      chunks,
    });
  } catch (err) {
    console.error("Elasticsearch document fetch failed:", err);
    return NextResponse.json(
      { error: "Failed to fetch document", details: String(err) },
      { status: 500 }
    );
  }
}
