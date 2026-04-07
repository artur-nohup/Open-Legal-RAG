type StepConfigValue = Record<string, unknown> | null | undefined;

export function normalizeRuleStepsInput(steps: unknown): {
  steps: unknown;
  error: string | null;
} {
  if (steps === undefined) {
    return { steps, error: null };
  }

  if (!Array.isArray(steps)) {
    return { steps, error: null };
  }

  const normalizedSteps: unknown[] = [];

  for (const step of steps) {
    if (!step || typeof step !== "object" || Array.isArray(step)) {
      normalizedSteps.push(step);
      continue;
    }

    const stepRecord = step as Record<string, unknown>;
    if (!("step_config" in stepRecord)) {
      normalizedSteps.push(stepRecord);
      continue;
    }

    const normalizedConfig = normalizeRuleStepConfigInput(stepRecord.step_config);
    if (normalizedConfig.error) {
      const prefix = typeof stepRecord.step_id === "string" && stepRecord.step_id.length > 0
        ? `Step "${stepRecord.step_id}" has invalid step_config`
        : "A step has invalid step_config";
      return { steps, error: `${prefix}: ${normalizedConfig.error}` };
    }

    normalizedSteps.push({
      ...stepRecord,
      step_config: normalizedConfig.value,
    });
  }

  return { steps: normalizedSteps, error: null };
}

function normalizeRuleStepConfigInput(value: unknown): {
  value: StepConfigValue;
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
