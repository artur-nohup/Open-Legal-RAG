import { NextRequest, NextResponse } from "next/server";
import { getPipelineStepSchema } from "@/lib/pipeline-step-schemas";

export async function GET(request: NextRequest) {
  const stepId = request.nextUrl.searchParams.get("step_id") ?? undefined;
  const result = getPipelineStepSchema(stepId);

  if (!result) {
    return NextResponse.json(
      { error: `Unknown step_id "${stepId}"` },
      { status: 404 },
    );
  }

  return NextResponse.json(result);
}
