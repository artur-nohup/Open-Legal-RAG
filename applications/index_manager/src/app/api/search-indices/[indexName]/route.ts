import { NextRequest, NextResponse } from "next/server";
import { deleteSearchIndex } from "@/lib/search-index-client";

const INDEX_NAME_PATTERN = /^[a-z0-9][a-z0-9_-]*$/;

export async function DELETE(
  _request: NextRequest,
  { params }: { params: Promise<{ indexName: string }> }
) {
  try {
    const { indexName: rawIndexName } = await params;
    const indexName = rawIndexName.trim();

    if (!INDEX_NAME_PATTERN.test(indexName)) {
      return NextResponse.json(
        {
          error:
            "Invalid indexName. Expected a lowercase Elasticsearch index name matching ^[a-z0-9][a-z0-9_-]*$",
        },
        { status: 400 }
      );
    }

    const result = await deleteSearchIndex(indexName);
    return NextResponse.json(result);
  } catch (error) {
    return NextResponse.json(
      { error: error instanceof Error ? error.message : "Unknown error" },
      { status: 500 }
    );
  }
}
