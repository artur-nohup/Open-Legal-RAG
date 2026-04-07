/**
 * Access control for pipeline MCP tools.
 * Configured via PIPELINE_ACCESS_LEVEL env var: "viewer" | "operator" | "admin"
 */

export type AccessLevel = "viewer" | "operator" | "admin";

const LEVEL_ORDER: AccessLevel[] = ["viewer", "operator", "admin"];

/**
 * Maps tool + action → minimum required access level.
 * Actions not listed here default to "viewer" (read-only).
 */
export const ACCESS_MATRIX: Record<string, Record<string, AccessLevel>> = {
  manage_rules: {
    list: "viewer",
    get: "viewer",
    versions: "viewer",
    create: "admin",
    update: "admin",
    patch: "admin",
    delete: "admin",
    rollback: "admin",
  },
  operate_pipeline: {
    preview: "operator",
    sync: "operator",
    validate: "viewer",
    rerun: "operator",
    rerun_errors: "operator",
    wake: "operator",
  },
  pipeline_kill_switch: {
    preview: "admin",
    execute: "admin",
    release: "admin",
  },
  manage_knowledge: {
    list: "viewer",
    get: "viewer",
    create: "admin",
    update: "admin",
    delete: "admin",
  },
  manage_search_index: {
    delete: "admin",
  },
  get_step_schemas: {
    read: "viewer",
  },
  describe_schema: {
    read: "viewer",
  },
  pipe_data: {
    pipe: "viewer",
    edit: "admin",
  },
  // explore_data, get_guide: all actions are "viewer"
};

export function getAccessLevel(): AccessLevel {
  const env = process.env.PIPELINE_ACCESS_LEVEL?.toLowerCase();
  if (env === "operator" || env === "admin") return env;
  return "viewer";
}

function meetsLevel(required: AccessLevel, actual: AccessLevel): boolean {
  return LEVEL_ORDER.indexOf(actual) >= LEVEL_ORDER.indexOf(required);
}

export function checkAccess(tool: string, action: string): void {
  const required = ACCESS_MATRIX[tool]?.[action] ?? "viewer";
  const actual = getAccessLevel();
  if (!meetsLevel(required, actual)) {
    throw new Error(
      `Access denied: "${tool}.${action}" requires "${required}" level, but current level is "${actual}". ` +
      `Set PIPELINE_ACCESS_LEVEL=${required} (or higher) to enable this action.`
    );
  }
}
