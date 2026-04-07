import { NextRequest, NextResponse } from "next/server";
import { getRule } from "@/lib/rule-queries";
import { listRuleDocumentsSql } from "@/lib/queries";

export async function GET(
  request: NextRequest,
  { params }: { params: Promise<{ ruleId: string }> }
) {
  try {
    const { ruleId } = await params;
    const rule = await getRule(ruleId);
    if (!rule) {
      return NextResponse.json({ error: "Rule not found" }, { status: 404 });
    }
    if (rule.manual_migration_required || !rule.match_sql) {
      return NextResponse.json(
        { error: "This rule is still in legacy_where mode and requires manual migration before documents can be listed." },
        { status: 409 }
      );
    }

    const sp = request.nextUrl.searchParams;

    const result = await listRuleDocumentsSql(
      rule.match_sql,
      parseInt(sp.get("page") || "1", 10),
      parseInt(sp.get("pageSize") || "25", 10),
      sp.get("sortField") || undefined,
      (sp.get("sortDirection") as "asc" | "desc") || undefined,
      sp.get("search") || undefined
    );

    return NextResponse.json(result);
  } catch (e) {
    return NextResponse.json(
      { error: e instanceof Error ? e.message : "Unknown error" },
      { status: 500 }
    );
  }
}
