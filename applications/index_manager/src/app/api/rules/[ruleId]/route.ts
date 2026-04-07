import { NextRequest, NextResponse } from "next/server";
import { getRule, updateRule, deleteRule, syncAllRules, validateMatchSql } from "@/lib/rule-queries";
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
    return NextResponse.json(rule);
  } catch (e) {
    return NextResponse.json(
      { error: e instanceof Error ? e.message : "Unknown error" },
      { status: 500 }
    );
  }
}

export async function PUT(
  request: NextRequest,
  { params }: { params: Promise<{ ruleId: string }> }
) {
  try {
    const { ruleId } = await params;
    const existing = await getRule(ruleId);
    if (!existing) {
      return NextResponse.json({ error: "Rule not found" }, { status: 404 });
    }
    const body = await request.json();

    if (existing.manual_migration_required && !body.match_sql) {
      return NextResponse.json(
        { error: "This rule is in legacy_where mode. Provide match_sql to migrate it to select_v1." },
        { status: 409 }
      );
    }
    if (body.where_sql !== undefined || body.latest_version_only !== undefined) {
      return NextResponse.json(
        { error: "Rules now use match_sql only. where_sql and latest_version_only are no longer accepted." },
        { status: 400 }
      );
    }

    if (body.steps !== undefined) {
      const normalizedSteps = normalizeRuleStepsInput(body.steps);
      if (normalizedSteps.error) {
        return NextResponse.json({ error: normalizedSteps.error }, { status: 400 });
      }
      body.steps = normalizedSteps.steps;

      const stepsError = validateSteps(body.steps);
      if (stepsError) {
        return NextResponse.json({ error: stepsError }, { status: 400 });
      }
    }

    let normalizedMatchSql: string | undefined;

    if (body.match_sql !== undefined) {
      if (!body.match_sql || typeof body.match_sql !== "string") {
        return NextResponse.json({ error: "match_sql must be a non-empty string" }, { status: 400 });
      }

      normalizedMatchSql = normalizeRuleSql(body.match_sql);
      const clientCheck = validateMatchSqlClient(normalizedMatchSql);
      if (!clientCheck.valid) {
        return NextResponse.json({ error: clientCheck.error }, { status: 400 });
      }

      const serverCheck = await validateMatchSql(normalizedMatchSql);
      if (!serverCheck.valid) {
        return NextResponse.json({ error: serverCheck.error }, { status: 400 });
      }
    }

    // Validate chunk_types for filterable steps
    const effectiveSteps = body.steps ?? existing.steps;
    const requiredConfigError = validateRequiredStepConfigs(effectiveSteps);
    if (requiredConfigError) {
      return NextResponse.json({ error: requiredConfigError }, { status: 400 });
    }
    const chunkError = validateChunkTypes(effectiveSteps);
    if (chunkError) {
      return NextResponse.json({ error: chunkError }, { status: 400 });
    }

    // Validate field_extraction_config when field_extraction step is included
    const hasFieldExtraction = effectiveSteps.some((s: { step_id: string }) => s.step_id === "field_extraction");
    if (hasFieldExtraction) {
      const feConfig = effectiveSteps.find((s: { step_id: string }) => s.step_id === "field_extraction")?.step_config;
      if (feConfig) {
        const feError = validateFieldExtractionConfig(feConfig);
        if (feError) {
          return NextResponse.json({ error: feError }, { status: 400 });
        }
      }
    }

    const hasAnonymisation = effectiveSteps.some((s: { step_id: string }) => s.step_id === "anonymisation");
    if (hasAnonymisation) {
      const anonymisationConfig = effectiveSteps.find((s: { step_id: string }) => s.step_id === "anonymisation")?.step_config;
      if (anonymisationConfig) {
        const anonymisationError = validateAnonymisationConfig(anonymisationConfig);
        if (anonymisationError) {
          return NextResponse.json({ error: anonymisationError }, { status: 400 });
        }
      }
    }

    // Validate indexing config when indexing step is included
    const hasIndexing = effectiveSteps.some((s: { step_id: string }) => s.step_id === "indexing");
    if (hasIndexing) {
      const idxConfig = effectiveSteps.find((s: { step_id: string }) => s.step_id === "indexing")?.step_config;
      if (idxConfig) {
        const idxError = validateIndexingConfig(idxConfig);
        if (idxError) {
          return NextResponse.json({ error: idxError }, { status: 400 });
        }
      }
    }

    const updated = await updateRule(ruleId, {
      name: body.name,
      description: body.description,
      match_sql: normalizedMatchSql,
      priority: body.priority,
      is_active: typeof body.active === "boolean" ? body.active : undefined,
      steps: body.steps,
    });

    return NextResponse.json(updated);
  } catch (e) {
    return NextResponse.json(
      { error: e instanceof Error ? e.message : "Unknown error" },
      { status: 500 }
    );
  }
}

export async function DELETE(
  _request: NextRequest,
  { params }: { params: Promise<{ ruleId: string }> }
) {
  try {
    const { ruleId } = await params;
    const existing = await getRule(ruleId);
    if (!existing) {
      return NextResponse.json({ error: "Rule not found" }, { status: 404 });
    }

    await deleteRule(ruleId);
    const sync_result = await syncAllRules();

    return NextResponse.json({ deleted: true, sync_result });
  } catch (e) {
    return NextResponse.json(
      { error: e instanceof Error ? e.message : "Unknown error" },
      { status: 500 }
    );
  }
}
