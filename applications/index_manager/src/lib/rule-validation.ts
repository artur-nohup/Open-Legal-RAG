import type { AnonymisationConfig, FieldExtractionConfig, IndexingConfig } from "./types";
import {
  ANONYMISATION_MODES,
  CHUNK_FILTERABLE_STEPS,
  CHUNK_TYPES,
  LLM_PROVIDERS,
  PIPELINE_STEPS,
  REASONING_EFFORTS,
} from "./types";

export function validateSteps(steps: unknown): string | null {
  if (!Array.isArray(steps) || steps.length === 0) {
    return "steps must be a non-empty array";
  }
  const validStepIds = new Set<string>(PIPELINE_STEPS as readonly string[]);
  const seenStepIds = new Set<string>();
  for (const step of steps) {
    if (!step || typeof step !== "object") {
      return "Each step must be an object";
    }
    if (!("step_id" in step) || typeof step.step_id !== "string") {
      return "Each step must have a step_id string";
    }
    if (!validStepIds.has(step.step_id)) {
      return `Unknown step_id "${step.step_id}"`;
    }
    if (seenStepIds.has(step.step_id)) {
      return `Duplicate step_id "${step.step_id}"`;
    }
    seenStepIds.add(step.step_id);
    if (!("enabled" in step) || typeof step.enabled !== "boolean") {
      return `Step "${step.step_id}" must include enabled: boolean`;
    }
    if ("step_config" in step && step.step_config !== null && step.step_config !== undefined && typeof step.step_config !== "object") {
      return `Step "${step.step_id}" step_config must be an object or null`;
    }
  }
  return null;
}

export function validateChunkTypes(steps: { step_id: string; step_config?: Record<string, unknown> | null }[]): string | null {
  const validTypes = new Set<string>(CHUNK_TYPES as unknown as string[]);

  // Also accept custom chunk types defined in the chunking step
  const chunkingStep = steps.find(s => s.step_id === "chunking");
  const customTypes = chunkingStep?.step_config?.custom_chunk_types;
  if (Array.isArray(customTypes)) {
    for (const ct of customTypes) {
      if (ct && typeof ct === "object" && "name" in ct && typeof (ct as { name: unknown }).name === "string") {
        validTypes.add((ct as { name: string }).name);
      }
    }
  }

  for (const step of steps) {
    if (!(CHUNK_FILTERABLE_STEPS as readonly string[]).includes(step.step_id)) continue;
    const chunkTypes = step.step_config?.chunk_types;
    if (chunkTypes === undefined || chunkTypes === null) continue;
    if (!Array.isArray(chunkTypes) || chunkTypes.length === 0) {
      return `Step "${step.step_id}": chunk_types must be a non-empty array`;
    }
    for (const ct of chunkTypes) {
      if (typeof ct !== "string" || !validTypes.has(ct)) {
        return `Step "${step.step_id}": invalid chunk_type "${ct}"`;
      }
    }
  }
  return null;
}

const VALID_DATA_TYPES = ["string", "number", "boolean", "date", "enum"];
const VALID_LLM_PROVIDERS = new Set<string>(LLM_PROVIDERS as readonly string[]);
const VALID_REASONING_EFFORTS = new Set<string>(REASONING_EFFORTS as readonly string[]);
const VALID_ANONYMISATION_MODES = new Set<string>(ANONYMISATION_MODES as readonly string[]);

function isPositiveInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value > 0;
}

function isNonNegativeInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}

export function validateFieldExtractionConfig(config: unknown): string | null {
  if (!config || typeof config !== "object") {
    return "field_extraction_config must be an object";
  }
  const c = config as FieldExtractionConfig;
  if (!Array.isArray(c.fields) || c.fields.length === 0) {
    return "field_extraction_config.fields must be a non-empty array";
  }
  if (typeof c.max_input_chars !== "number" || c.max_input_chars <= 0) {
    return "field_extraction_config.max_input_chars must be a positive number";
  }
  const names = new Set<string>();
  for (const field of c.fields) {
    if (!field.name || typeof field.name !== "string") {
      return "Each field must have a non-empty name";
    }
    if (names.has(field.name)) {
      return `Duplicate field name: ${field.name}`;
    }
    names.add(field.name);
    if (!VALID_DATA_TYPES.includes(field.data_type)) {
      return `Invalid data_type "${field.data_type}" for field "${field.name}"`;
    }
    if (field.data_type === "enum") {
      if (!Array.isArray(field.enum_options) || field.enum_options.length === 0) {
        return `Field "${field.name}" with data_type "enum" must have non-empty enum_options`;
      }
    }
  }
  return null;
}

export function validateIndexingConfig(config: unknown): string | null {
  if (!config || typeof config !== "object") {
    return "indexing config must be an object";
  }
  const c = config as IndexingConfig;
  if (!c.index_name || typeof c.index_name !== "string") {
    return "index_name is required";
  }
  if (!/^[a-z0-9][a-z0-9_-]*$/.test(c.index_name)) {
    return "index_name must start with lowercase letter/number and contain only lowercase letters, numbers, hyphens, underscores";
  }
  if (!Array.isArray(c.metadata_fields)) {
    return "metadata_fields must be an array";
  }
  for (const mf of c.metadata_fields) {
    if (!mf.source || !mf.es_field || !mf.es_type) {
      return "Each metadata field must have source, es_field, and es_type";
    }
  }
  if (typeof c.include_field_extraction !== "boolean") {
    return "include_field_extraction must be a boolean";
  }
  if (c.include_field_extraction && (!Array.isArray(c.field_extraction_fields) || c.field_extraction_fields.length === 0)) {
    return "field_extraction_fields must be a non-empty array when include_field_extraction is true";
  }
  return null;
}

export function validateAnonymisationConfig(config: unknown): string | null {
  if (!config || typeof config !== "object") {
    return "anonymisation config must be an object";
  }

  const c = config as AnonymisationConfig & Record<string, unknown>;

  if ("temperature" in c) {
    return 'Anonymisation config does not support "temperature"';
  }

  if (c.mode !== undefined && c.mode !== null) {
    if (typeof c.mode !== "string" || !VALID_ANONYMISATION_MODES.has(c.mode)) {
      return `Invalid anonymisation mode "${String(c.mode)}"`;
    }
  }

  if (c.parallel_workers !== undefined && c.parallel_workers !== null && !isPositiveInteger(c.parallel_workers)) {
    return "parallel_workers must be a positive integer";
  }

  if (c.include_regex !== undefined && typeof c.include_regex !== "boolean") {
    return "include_regex must be a boolean";
  }

  if (c.fuzzy_threshold !== undefined && c.fuzzy_threshold !== null) {
    if (!isNonNegativeInteger(c.fuzzy_threshold) || c.fuzzy_threshold > 100) {
      return "fuzzy_threshold must be an integer between 0 and 100";
    }
  }

  if (c.max_chunk_chars !== undefined && c.max_chunk_chars !== null && !isPositiveInteger(c.max_chunk_chars)) {
    return "max_chunk_chars must be a positive integer";
  }

  if (c.overlap_chars !== undefined && c.overlap_chars !== null && !isNonNegativeInteger(c.overlap_chars)) {
    return "overlap_chars must be a non-negative integer";
  }

  if (c.llm_provider !== undefined && c.llm_provider !== null) {
    if (typeof c.llm_provider !== "string" || !VALID_LLM_PROVIDERS.has(c.llm_provider)) {
      return `Invalid anonymisation llm_provider "${String(c.llm_provider)}"`;
    }
  }

  if (c.llm_model !== undefined && c.llm_model !== null && typeof c.llm_model !== "string") {
    return "llm_model must be a string";
  }

  if (c.llm_endpoint !== undefined && c.llm_endpoint !== null && typeof c.llm_endpoint !== "string") {
    return "llm_endpoint must be a string";
  }

  if (c.llm_api_key_env !== undefined && c.llm_api_key_env !== null && typeof c.llm_api_key_env !== "string") {
    return "llm_api_key_env must be a string";
  }

  if (c.reasoning_effort !== undefined && c.reasoning_effort !== null) {
    if (typeof c.reasoning_effort !== "string" || !VALID_REASONING_EFFORTS.has(c.reasoning_effort)) {
      return `Invalid reasoning_effort "${String(c.reasoning_effort)}"`;
    }
  }

  if (c.llm_provider === "custom") {
    if (!c.llm_endpoint || typeof c.llm_endpoint !== "string") {
      return 'llm_provider "custom" requires llm_endpoint';
    }
    if (!c.llm_model || typeof c.llm_model !== "string") {
      return 'llm_provider "custom" requires llm_model';
    }
  }

  return null;
}
