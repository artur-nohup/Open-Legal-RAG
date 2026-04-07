import { NextRequest, NextResponse } from "next/server";
import { getRule } from "@/lib/rule-queries";
import { validateRulePipeline } from "@/lib/queries";
import type { PipelineValidationResult } from "@/lib/types";

export async function POST(request: NextRequest) {
  try {
    const body = await request.json();
    const { ruleId } = body;

    if (!ruleId) {
      return NextResponse.json(
        { error: "ruleId is required" },
        { status: 400 }
      );
    }

    const rule = await getRule(ruleId);
    if (!rule) {
      return NextResponse.json({ error: "Rule not found" }, { status: 404 });
    }
    if (rule.manual_migration_required) {
      return NextResponse.json(
        { error: "This rule is still in legacy_where mode and requires manual migration before it can be validated." },
        { status: 409 }
      );
    }

    const { totalMatched, steps } = await validateRulePipeline(ruleId);

    const result: PipelineValidationResult = {
      ruleId: rule.id,
      ruleName: rule.name,
      totalMatched,
      steps,
      validatedAt: new Date().toISOString(),
    };

    return NextResponse.json(result);
  } catch (e) {
    return NextResponse.json(
      { error: e instanceof Error ? e.message : "Unknown error" },
      { status: 500 }
    );
  }
}
