import { NextResponse } from "next/server";
import { listRules, countRuleMatchesSql } from "@/lib/rule-queries";

export async function GET() {
  try {
    const rules = await listRules();

    const counts: Record<string, number | null> = {};
    await Promise.all(
      rules.map(async (rule) => {
        if (rule.manual_migration_required || !rule.match_sql) {
          counts[rule.id] = null;
          return;
        }
        counts[rule.id] = await countRuleMatchesSql(rule.match_sql);
      })
    );

    return NextResponse.json(counts);
  } catch (e) {
    return NextResponse.json(
      { error: e instanceof Error ? e.message : "Unknown error" },
      { status: 500 }
    );
  }
}
