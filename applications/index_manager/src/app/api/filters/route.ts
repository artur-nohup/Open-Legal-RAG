import { NextResponse } from "next/server";
import { getFilterOptions } from "@/lib/queries";

export async function GET() {
  try {
    const filters = await getFilterOptions();
    return NextResponse.json(filters);
  } catch (e) {
    return NextResponse.json(
      { error: e instanceof Error ? e.message : "Unknown error" },
      { status: 500 }
    );
  }
}
