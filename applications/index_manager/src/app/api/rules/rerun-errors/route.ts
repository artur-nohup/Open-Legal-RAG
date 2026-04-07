import { NextRequest, NextResponse } from "next/server";
import { assertPipelineMutationsAllowed } from "@/lib/pipeline-control";
import {
  getPipelineSteps,
  getRule,
  rerunErroredStepsGlobal,
  rerunErroredSteps,
} from "@/lib/rule-queries";

export async function POST(request: NextRequest) {
  try {
    await assertPipelineMutationsAllowed("rerun_errors");
    const body = await request.json();
    const { rule_id, step_ids } = body;

    if (!Array.isArray(step_ids) || step_ids.length === 0) {
      return NextResponse.json({ error: "step_ids must be a non-empty array" }, { status: 400 });
    }

    // Validate step_ids against registered pipeline steps
    const pipelineSteps = await getPipelineSteps();
    const validStepIds = new Set(pipelineSteps.map((s) => s.step_id));
    const invalid = step_ids.filter((id: string) => !validStepIds.has(id));
    if (invalid.length > 0) {
      return NextResponse.json(
        { error: `Invalid step_ids: ${invalid.join(", ")}` },
        { status: 400 }
      );
    }

    if (rule_id) {
      const rule = await getRule(rule_id);
      if (!rule) {
        return NextResponse.json({ error: "Rule not found" }, { status: 404 });
      }
      const result = await rerunErroredSteps(rule_id, step_ids);
      return NextResponse.json(result);
    }

    const result = await rerunErroredStepsGlobal(step_ids);
    return NextResponse.json(result);
  } catch (e) {
    return NextResponse.json(
      { error: e instanceof Error ? e.message : "Unknown error" },
      { status: 500 }
    );
  }
}
