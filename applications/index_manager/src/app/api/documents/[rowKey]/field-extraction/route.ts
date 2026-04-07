import { NextRequest, NextResponse } from "next/server";
import { getDocumentFieldExtraction } from "@/lib/queries";

export async function GET(
  _request: NextRequest,
  { params }: { params: Promise<{ rowKey: string }> }
) {
  try {
    const { rowKey } = await params;
    const result = await getDocumentFieldExtraction(rowKey);

    if (!result) {
      return NextResponse.json(
        { error: "No field extraction found for this document" },
        { status: 404 }
      );
    }

    return NextResponse.json(result);
  } catch (e) {
    return NextResponse.json(
      { error: e instanceof Error ? e.message : "Unknown error" },
      { status: 500 }
    );
  }
}
