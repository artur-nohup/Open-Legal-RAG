import { NextRequest, NextResponse } from "next/server";
import { getRule, listRuleVersions, rollbackRule } from "@/lib/rule-queries";

export async function GET(
  _request: NextRequest,
  { params }: { params: Promise<{ ruleId: string }> }
) {
  try {
    const { ruleId } = await params;
    const rule = await getRule(ruleId);
    if (!rule) {
      return NextResponse.json({ error: "Rule not found" }, { status: 404 });
    }
    const versions = await listRuleVersions(ruleId);
    return NextResponse.json(versions);
  } catch (e) {
    return NextResponse.json(
      { error: e instanceof Error ? e.message : "Unknown error" },
      { status: 500 }
    );
  }
}

export async function POST(
  request: NextRequest,
  { params }: { params: Promise<{ ruleId: string }> }
) {
  try {
    const { ruleId } = await params;
    const body = await request.json();
    const { version_num } = body;

    if (typeof version_num !== "number" || version_num < 1) {
      return NextResponse.json({ error: "version_num must be a positive integer" }, { status: 400 });
    }

    const rule = await getRule(ruleId);
    if (!rule) {
      return NextResponse.json({ error: "Rule not found" }, { status: 404 });
    }
    if (rule.manual_migration_required) {
      return NextResponse.json(
        { error: "This rule is still in legacy_where mode and requires manual migration before rollback is allowed." },
        { status: 409 }
      );
    }

    const updated = await rollbackRule(ruleId, version_num);
    if (!updated) {
      return NextResponse.json({ error: "Version not found" }, { status: 404 });
    }

    return NextResponse.json(updated);
  } catch (e) {
    return NextResponse.json(
      { error: e instanceof Error ? e.message : "Unknown error" },
      { status: 500 }
    );
  }
}
