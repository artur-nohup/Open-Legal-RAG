import { NextResponse } from "next/server";
import { assertPipelineMutationsAllowed } from "@/lib/pipeline-control";
import { syncAllRules } from "@/lib/rule-queries";

export async function POST() {
  try {
    await assertPipelineMutationsAllowed("sync");
    const result = await syncAllRules();
    return NextResponse.json(result);
  } catch (e) {
    return NextResponse.json(
      { error: e instanceof Error ? e.message : "Unknown error" },
      { status: 500 }
    );
  }
}
