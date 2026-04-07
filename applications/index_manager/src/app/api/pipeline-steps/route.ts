import { NextResponse } from "next/server";
import { getPipelineSteps } from "@/lib/rule-queries";

export async function GET() {
  try {
    const steps = await getPipelineSteps();
    return NextResponse.json(steps);
  } catch (e) {
    return NextResponse.json(
      { error: e instanceof Error ? e.message : "Unknown error" },
      { status: 500 }
    );
  }
}
