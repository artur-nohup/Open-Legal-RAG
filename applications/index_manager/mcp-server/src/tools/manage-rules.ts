import { z } from "zod";
import type { CallToolResult } from "@modelcontextprotocol/sdk/types.js";
import type { ApiClient } from "../api-client.js";
import { checkAccess } from "../access.js";
import { validateCommand } from "../blocked-commands.js";
import { execPipedCommand } from "../stdin-command.js";

const stepConfigSchema = z.union([
  z.record(z.string(), z.unknown()),
  z.string(),
  z.null(),
]).transform((value, ctx) => {
  const normalized = normalizeStepConfigInput(value);
  if (normalized.error) {
    ctx.addIssue({
      code: z.ZodIssueCode.custom,
      message: normalized.error,
    });
    return z.NEVER;
  }
  return normalized.value;
});

const stepSchema = z.object({
  step_id: z.string().describe("Pipeline step identifier (extraction, field_extraction, chunking, anonymisation, embedding, indexing)"),
  enabled: z.boolean().describe("Whether this step should run for matched documents"),
  step_config: stepConfigSchema.optional()
    .describe("Step-specific configuration. Pass an object or null, not a quoted JSON string. Stringified JSON is accepted for compatibility. Required for field_extraction and indexing. Call get_guide() for schemas."),
});

export const manageRulesSchema = z.object({
  action: z.enum(["list", "get", "create", "update", "patch", "delete", "versions", "rollback"])
    .describe("list: all rules (compact summary). get: single rule with full details. create/update/delete: mutate. patch: shell-transform one rule field or step_config. versions: change history. rollback: restore previous version."),
  rule_id: z.string().optional()
    .describe("Rule UUID. Required for get, update, patch, delete, versions, rollback."),
  name: z.string().optional()
    .describe("Rule name. Required for create."),
  description: z.string().optional()
    .describe("Human-readable rule description"),
  match_sql: z.string().optional()
    .describe("Full SELECT rule query that returns a single row_key column. Required for create."),
  priority: z.number().int().optional()
    .describe("Rule priority (lower numbers apply first). Default: 0."),
  active: z.boolean().optional()
    .describe("Whether rule is active. Inactive rules are skipped during sync."),
  steps: z.array(stepSchema).optional()
    .describe("Pipeline steps to run. Required for create. Each needs step_id, enabled, and optional step_config."),
  include_counts: z.boolean().optional()
    .describe("For 'list' action: also fetch matched document counts per rule"),
  version_num: z.number().int().min(1).optional()
    .describe("For 'rollback' action: version number to restore. Use 'versions' action to find available versions."),
  patch_target: z.enum(["match_sql", "description", "step_config"]).optional()
    .describe("For 'patch': which part of the rule to transform. step_config requires step_id."),
  step_id: z.string().optional()
    .describe("For 'patch' with patch_target='step_config': which step to patch."),
  command: z.string().optional()
    .describe("For 'patch': bash command that receives the current value on stdin and returns the new value on stdout."),
  timeout: z.number().int().min(1000).max(120000).optional()
    .describe("For 'patch': command timeout in ms. Default 30000."),
});

export type ManageRulesInput = z.infer<typeof manageRulesSchema>;

export const manageRulesDescription =
  "Create, read, update, and delete pipeline rules. Rules are SQL-first: new or edited rules use match_sql, a full SELECT returning row_key. 'list' returns compact summaries (no match_sql/steps) — " +
  "use 'get' for full rule details. Updates are PARTIAL — only send fields you want to change " +
  "(e.g. {action: 'update', rule_id: '...', active: false} to deactivate). Creating/updating does NOT trigger " +
  "processing; call operate_pipeline(action: 'sync') after to enqueue work. Untouched legacy_where rules are visible but blocked until manually migrated. " +
  "When sending steps, pass step_config as a JSON object or null; do not stringify it. The server also accepts stringified JSON for compatibility. " +
  "Use action='patch' when you want to shell-transform match_sql, description, or one step_config without rewriting the whole value. " +
  "'versions' returns compact change history showing which fields changed between versions. " +
  "To migrate a legacy_where rule: use update with match_sql set to the migrated SQL — this flips the rule to select_v1. " +
  "Call get_guide() for step_config schemas and SELECT rule guidance.";

export async function manageRules(apiClient: ApiClient, args: ManageRulesInput): Promise<CallToolResult> {
  checkAccess("manage_rules", args.action);

  let result: unknown;

  switch (args.action) {
    case "list": {
      const rules = await apiClient.get<Record<string, unknown>[]>("/api/rules");
      const compact = Array.isArray(rules) ? rules.map(compactRule) : rules;
      if (args.include_counts) {
        const counts = await apiClient.get("/api/rules/counts");
        result = { rules: compact, counts };
      } else {
        result = compact;
      }
      break;
    }

    case "get": {
      if (!args.rule_id) return error("rule_id is required for 'get'");
      result = await apiClient.get(`/api/rules/${args.rule_id}`);
      break;
    }

    case "create": {
      if (!args.name) return error("name is required for 'create'");
      if (!args.match_sql) return error("match_sql is required for 'create'");
      if (!args.steps || args.steps.length === 0) return error("steps is required for 'create'");
      result = await apiClient.post("/api/rules", {
        name: args.name,
        description: args.description || "",
        match_sql: args.match_sql,
        priority: args.priority ?? 0,
        active: args.active ?? true,
        steps: args.steps,
      });
      break;
    }

    case "update": {
      if (!args.rule_id) return error("rule_id is required for 'update'");
      const body: Record<string, unknown> = {};
      if (args.name !== undefined) body.name = args.name;
      if (args.description !== undefined) body.description = args.description;
      if (args.match_sql !== undefined) body.match_sql = args.match_sql;
      if (args.priority !== undefined) body.priority = args.priority;
      if (args.active !== undefined) body.active = args.active;
      if (args.steps !== undefined) body.steps = args.steps;
      result = await apiClient.put(`/api/rules/${args.rule_id}`, body);
      break;
    }

    case "patch": {
      if (!args.rule_id) return error("rule_id is required for 'patch'");
      if (!args.patch_target) return error("patch_target is required for 'patch'");
      if (!args.command) return error("command is required for 'patch'");
      const cmdError = validateCommand(args.command);
      if (cmdError) return error(cmdError);
      result = await patchRule(apiClient, args);
      break;
    }

    case "delete": {
      if (!args.rule_id) return error("rule_id is required for 'delete'");
      result = await apiClient.delete(`/api/rules/${args.rule_id}`);
      break;
    }

    case "versions": {
      if (!args.rule_id) return error("rule_id is required for 'versions'");
      const versions = await apiClient.get<Record<string, unknown>[]>(`/api/rules/${args.rule_id}/versions`);
      result = Array.isArray(versions) ? compactVersions(versions) : versions;
      break;
    }

    case "rollback": {
      if (!args.rule_id) return error("rule_id is required for 'rollback'");
      if (args.version_num === undefined) return error("version_num is required for 'rollback'");
      result = await apiClient.post(`/api/rules/${args.rule_id}/versions`, {
        version_num: args.version_num,
      });
      break;
    }
  }

  return {
    content: [{ type: "text", text: JSON.stringify(result, null, 2) }],
  };
}

function error(msg: string): CallToolResult {
  return { content: [{ type: "text", text: `Error: ${msg}` }], isError: true };
}

async function patchRule(apiClient: ApiClient, args: ManageRulesInput): Promise<Record<string, unknown>> {
  const rule = await apiClient.get<Record<string, unknown>>(`/api/rules/${args.rule_id}`);
  if (rule.manual_migration_required) {
    throw new Error("This rule is still in legacy_where mode and requires manual migration before it can be patched.");
  }

  const timeout = args.timeout ?? 30000;
  let currentValue = "";
  let updateBody: Record<string, unknown> = {};

  switch (args.patch_target) {
    case "match_sql": {
      const currentSql = rule.match_sql;
      if (typeof currentSql !== "string" || currentSql.length === 0) {
        throw new Error("Rule does not have a runnable match_sql value to patch.");
      }
      currentValue = currentSql;
      break;
    }

    case "description": {
      currentValue = typeof rule.description === "string" ? rule.description : "";
      break;
    }

    case "step_config": {
      if (!args.step_id) {
        throw new Error("step_id is required when patch_target is 'step_config'");
      }
      const steps = getRuleSteps(rule);
      const step = steps.find((candidate) => candidate.step_id === args.step_id);
      if (!step) {
        throw new Error(`Rule does not contain step '${args.step_id}'`);
      }
      currentValue = JSON.stringify(step.step_config ?? {}, null, 2);
      break;
    }

    default:
      throw new Error(`Unsupported patch_target "${String(args.patch_target)}"`);
  }

  const { stdout, stderr } = await execPipedCommand(args.command!, currentValue, timeout);
  const nextValue = stdout.trimEnd();

  switch (args.patch_target) {
    case "match_sql":
      if (!nextValue.trim()) {
        throw new Error("Patched match_sql cannot be empty.");
      }
      updateBody = { match_sql: nextValue };
      break;

    case "description":
      updateBody = { description: nextValue };
      break;

    case "step_config": {
      const steps = getRuleSteps(rule);
      const parsedConfig = parsePatchedStepConfig(nextValue);
      updateBody = {
        steps: steps.map((step) =>
          step.step_id === args.step_id
            ? { ...step, step_config: parsedConfig }
            : step
        ),
      };
      break;
    }

    default:
      throw new Error(`Unsupported patch_target "${String(args.patch_target)}"`);
  }

  const updatedRule = await apiClient.put(`/api/rules/${args.rule_id}`, updateBody);
  return stderr
    ? { rule: updatedRule, stderr }
    : { rule: updatedRule };
}

function getRuleSteps(rule: Record<string, unknown>): Array<{ step_id: string; enabled: boolean; step_config: unknown }> {
  const raw = Array.isArray(rule.steps) ? rule.steps : [];
  return raw
    .filter((step): step is Record<string, unknown> => typeof step === "object" && step !== null)
    .map((step) => ({
      step_id: typeof step.step_id === "string" ? step.step_id : "",
      enabled: Boolean(step.enabled),
      step_config: normalizeExistingStepConfig(step.step_id, step.step_config),
    }))
    .filter((step) => step.step_id.length > 0);
}

function parsePatchedStepConfig(output: string): Record<string, unknown> | null {
  const trimmed = output.trim();
  if (!trimmed) {
    throw new Error("Patched step_config cannot be empty. Return JSON such as {} or null.");
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(trimmed);
  } catch (error) {
    throw new Error(`Patched step_config must be valid JSON: ${error instanceof Error ? error.message : String(error)}`);
  }

  if (parsed !== null && (typeof parsed !== "object" || Array.isArray(parsed))) {
    throw new Error("Patched step_config must be a JSON object or null.");
  }

  return parsed as Record<string, unknown> | null;
}

function normalizeExistingStepConfig(stepId: unknown, value: unknown): Record<string, unknown> | null {
  const normalized = normalizeStepConfigInput(value);
  if (normalized.error) {
    const label = typeof stepId === "string" && stepId.length > 0
      ? `step "${stepId}"`
      : "step";
    throw new Error(`Rule contains invalid step_config for ${label}: ${normalized.error}`);
  }
  return normalized.value ?? null;
}

function normalizeStepConfigInput(value: unknown): {
  value: Record<string, unknown> | null | undefined;
  error: string | null;
} {
  if (value === undefined || value === null) {
    return { value, error: null };
  }

  if (typeof value === "object" && !Array.isArray(value)) {
    return { value: value as Record<string, unknown>, error: null };
  }

  if (typeof value !== "string") {
    return { value: undefined, error: "step_config must be an object, a JSON object string, or null." };
  }

  const trimmed = value.trim();
  if (!trimmed) {
    return { value: undefined, error: "step_config string must not be empty." };
  }

  let parsed: unknown = trimmed;
  for (let depth = 0; depth < 2 && typeof parsed === "string"; depth += 1) {
    try {
      parsed = JSON.parse(parsed);
    } catch (error) {
      return {
        value: undefined,
        error: `step_config string must be valid JSON: ${error instanceof Error ? error.message : String(error)}`,
      };
    }
  }

  if (parsed !== null && (typeof parsed !== "object" || Array.isArray(parsed))) {
    return { value: undefined, error: "step_config must decode to an object or null." };
  }

  return { value: parsed as Record<string, unknown> | null, error: null };
}

/** Strip verbose fields from a rule for list responses. */
function compactRule(rule: Record<string, unknown>): Record<string, unknown> {
  const steps = Array.isArray(rule.steps) ? rule.steps : [];
  return {
    id: rule.id,
    name: rule.name,
    description: rule.description,
    rule_sql_mode: rule.rule_sql_mode,
    manual_migration_required: rule.manual_migration_required,
    priority: rule.priority,
    active: rule.active,
    version_num: rule.version_num,
    step_summary: steps.map((s: Record<string, unknown>) =>
      `${s.step_id}${s.enabled ? "" : " (disabled)"}`
    ).join(", "),
    created_at: rule.created_at,
    updated_at: rule.updated_at,
  };
}

/** Compact version history: show only what changed between versions. */
function compactVersions(versions: Record<string, unknown>[]): Record<string, unknown>[] {
  const COMPARED_FIELDS = ["name", "description", "match_sql", "rule_sql_mode", "priority", "steps"];

  // Sort by version_num ascending so we can diff adjacent versions
  const sorted = [...versions].sort(
    (a, b) => Number(a.version_num ?? 0) - Number(b.version_num ?? 0)
  );

  return sorted.map((v, i) => {
    let changed_fields: string[];
    if (i === 0) {
      changed_fields = ["initial"];
    } else {
      const prev = sorted[i - 1];
      changed_fields = COMPARED_FIELDS.filter((field) => {
        const cur = JSON.stringify(v[field] ?? null);
        const old = JSON.stringify(prev[field] ?? null);
        return cur !== old;
      });
      if (changed_fields.length === 0) changed_fields = ["(metadata only)"];
    }

    return {
      version_num: v.version_num,
      name: v.name,
      rule_sql_mode: v.rule_sql_mode,
      priority: v.priority,
      is_active: v.is_active ?? v.active,
      created_at: v.created_at,
      changed_fields,
    };
  });
}
