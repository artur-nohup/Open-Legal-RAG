import { NextRequest, NextResponse } from "next/server";
import { listRules, createRule, validateMatchSql } from "@/lib/rule-queries";
import { validateMatchSqlClient } from "@/lib/sql-validation";
import { normalizeRuleSql } from "@/lib/rule-sql-normalization";
import { normalizeRuleStepsInput } from "@/lib/rule-step-input";
import {
  validateAnonymisationConfig,
  validateSteps,
  validateChunkTypes,
  validateFieldExtractionConfig,
  validateIndexingConfig,
} from "@/lib/rule-validation";
import { validateRequiredStepConfigs } from "@/lib/pipeline-step-schemas";

export async function GET() {
  try {
    const rules = await listRules();
    return NextResponse.json(rules);
  } catch (e) {
    return NextResponse.json(
      { error: e instanceof Error ? e.message : "Unknown error" },
      { status: 500 }
    );
  }
}

export async function POST(request: NextRequest) {
  try {
    const body = await request.json();
    const normalizedSteps = normalizeRuleStepsInput(body.steps);
    if (normalizedSteps.error) {
      return NextResponse.json({ error: normalizedSteps.error }, { status: 400 });
    }
    body.steps = normalizedSteps.steps;

    if (!body.name || typeof body.name !== "string") {
      return NextResponse.json({ error: "name is required" }, { status: 400 });
    }

    const stepsError = validateSteps(body.steps);
    if (stepsError) {
      return NextResponse.json({ error: stepsError }, { status: 400 });
    }
    const requiredConfigError = validateRequiredStepConfigs(body.steps);
    if (requiredConfigError) {
      return NextResponse.json({ error: requiredConfigError }, { status: 400 });
    }

    if (body.where_sql !== undefined || body.latest_version_only !== undefined) {
      return NextResponse.json(
        { error: "Rules now use match_sql only. where_sql and latest_version_only are no longer accepted." },
        { status: 400 }
      );
    }

    if (!body.match_sql || typeof body.match_sql !== "string") {
      return NextResponse.json({ error: "match_sql is required" }, { status: 400 });
    }

    const normalizedMatchSql = normalizeRuleSql(body.match_sql);

    const clientCheck = validateMatchSqlClient(normalizedMatchSql);
    if (!clientCheck.valid) {
      return NextResponse.json({ error: clientCheck.error }, { status: 400 });
    }

    const serverCheck = await validateMatchSql(normalizedMatchSql);
    if (!serverCheck.valid) {
      return NextResponse.json({ error: serverCheck.error }, { status: 400 });
    }

    // Validate chunk_types for filterable steps
    const chunkError = validateChunkTypes(body.steps);
    if (chunkError) {
      return NextResponse.json({ error: chunkError }, { status: 400 });
    }

    // Validate field_extraction_config when field_extraction step is included
    const hasFieldExtraction = body.steps.some((s: { step_id: string }) => s.step_id === "field_extraction");
    if (hasFieldExtraction) {
      const feConfig = body.steps.find((s: { step_id: string }) => s.step_id === "field_extraction")?.step_config;
      if (feConfig) {
        const feError = validateFieldExtractionConfig(feConfig);
        if (feError) {
          return NextResponse.json({ error: feError }, { status: 400 });
        }
      }
    }

    const hasAnonymisation = body.steps.some((s: { step_id: string }) => s.step_id === "anonymisation");
    if (hasAnonymisation) {
      const anonymisationConfig = body.steps.find((s: { step_id: string }) => s.step_id === "anonymisation")?.step_config;
      if (anonymisationConfig) {
        const anonymisationError = validateAnonymisationConfig(anonymisationConfig);
        if (anonymisationError) {
          return NextResponse.json({ error: anonymisationError }, { status: 400 });
        }
      }
    }

    // Validate indexing config when indexing step is included
    const hasIndexing = body.steps.some((s: { step_id: string }) => s.step_id === "indexing");
    if (hasIndexing) {
      const idxConfig = body.steps.find((s: { step_id: string }) => s.step_id === "indexing")?.step_config;
      if (idxConfig) {
        const idxError = validateIndexingConfig(idxConfig);
        if (idxError) {
          return NextResponse.json({ error: idxError }, { status: 400 });
        }
      }
    }

    const rule = await createRule({
      name: body.name,
      description: body.description || "",
      match_sql: normalizedMatchSql,
      priority: typeof body.priority === "number" ? body.priority : 0,
      is_active: typeof body.active === "boolean" ? body.active : true,
      steps: body.steps,
    });

    return NextResponse.json(rule, { status: 201 });
  } catch (e) {
    return NextResponse.json(
      { error: e instanceof Error ? e.message : "Unknown error" },
      { status: 500 }
    );
  }
}
