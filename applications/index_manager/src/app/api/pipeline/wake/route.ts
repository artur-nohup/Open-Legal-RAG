import { NextResponse } from "next/server";
import { assertPipelineMutationsAllowed } from "@/lib/pipeline-control";
import { wakePipelineBridge } from "@/lib/rule-queries";

export const maxDuration = 30;

export async function POST() {
  try {
    await assertPipelineMutationsAllowed("wake");
    const result = await wakePipelineBridge();
    return NextResponse.json(result);
  } catch (e) {
    return NextResponse.json(
      { error: e instanceof Error ? e.message : "Unknown error" },
      { status: 500 }
    );
  }
}
