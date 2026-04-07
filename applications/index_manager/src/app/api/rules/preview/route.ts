import { NextRequest, NextResponse } from "next/server";
import { validateMatchSqlClient } from "@/lib/sql-validation";
import { validateMatchSql } from "@/lib/rule-queries";
import { normalizeRuleSql } from "@/lib/rule-sql-normalization";
import { previewSync } from "@/lib/queries";
import { normalizeRuleStepsInput } from "@/lib/rule-step-input";
import {
  validateSteps,
  validateChunkTypes,
  validateFieldExtractionConfig,
  validateIndexingConfig,
} from "@/lib/rule-validation";
import { validateRequiredStepConfigs } from "@/lib/pipeline-step-schemas";

export async function POST(request: NextRequest) {
  try {
    const body = await request.json();
    const normalizedSteps = normalizeRuleStepsInput(body.steps);
    if (normalizedSteps.error) {
      return NextResponse.json({ error: normalizedSteps.error }, { status: 400 });
    }
    body.steps = normalizedSteps.steps;
    const { match_sql } = body;
    const steps = body.steps;

    if (body.where_sql !== undefined || body.latest_version_only !== undefined) {
      return NextResponse.json(
        { error: "Rules now use match_sql only. where_sql and latest_version_only are no longer accepted." },
        { status: 400 }
      );
    }

    if (!match_sql || typeof match_sql !== "string") {
      return NextResponse.json({ error: "match_sql is required" }, { status: 400 });
    }

    const normalizedMatchSql = normalizeRuleSql(match_sql);
    const clientCheck = validateMatchSqlClient(normalizedMatchSql);
    if (!clientCheck.valid) {
      return NextResponse.json({ error: clientCheck.error }, { status: 400 });
    }

    const serverCheck = await validateMatchSql(normalizedMatchSql);
    if (!serverCheck.valid) {
      return NextResponse.json({ error: serverCheck.error }, { status: 400 });
    }

    const stepsError = validateSteps(steps);
    if (stepsError) {
      return NextResponse.json({ error: stepsError }, { status: 400 });
    }

    const requiredConfigError = validateRequiredStepConfigs(steps);
    if (requiredConfigError) {
      return NextResponse.json({ error: requiredConfigError }, { status: 400 });
    }

    const chunkError = validateChunkTypes(steps);
    if (chunkError) {
      return NextResponse.json({ error: chunkError }, { status: 400 });
    }

    const hasFieldExtraction = steps.some((s: { step_id: string }) => s.step_id === "field_extraction");
    if (hasFieldExtraction) {
      const feConfig = steps.find((s: { step_id: string }) => s.step_id === "field_extraction")?.step_config;
      if (feConfig) {
        const feError = validateFieldExtractionConfig(feConfig);
        if (feError) {
          return NextResponse.json({ error: feError }, { status: 400 });
        }
      }
    }

    const hasIndexing = steps.some((s: { step_id: string }) => s.step_id === "indexing");
    if (hasIndexing) {
      const idxConfig = steps.find((s: { step_id: string }) => s.step_id === "indexing")?.step_config;
      if (idxConfig) {
        const idxError = validateIndexingConfig(idxConfig);
        if (idxError) {
          return NextResponse.json({ error: idxError }, { status: 400 });
        }
      }
    }

    const result = await previewSync(normalizedMatchSql, steps);
    return NextResponse.json(result);
  } catch (e) {
    return NextResponse.json(
      { error: e instanceof Error ? e.message : "Unknown error" },
      { status: 500 }
    );
  }
}
