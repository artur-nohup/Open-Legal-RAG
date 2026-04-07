import {
  ANONYMISATION_MODES,
  CHUNK_FILTERABLE_STEPS,
  CHUNK_TYPES,
  DEFAULT_CHUNK_TYPES,
  DOCUMENT_METADATA_COLUMNS,
  ES_FIELD_TYPES,
  LLM_PROVIDERS,
  PIPELINE_STEPS,
  REASONING_EFFORTS,
  type PipelineStepId,
  type RuleStep,
} from "./types";

type ConfigNodeType = "string" | "number" | "boolean" | "object" | "array";

export interface ConfigSchemaNode {
  type: ConfigNodeType;
  description?: string;
  required?: string[];
  properties?: Record<string, ConfigSchemaNode>;
  items?: ConfigSchemaNode;
  enum?: string[];
  pattern?: string;
  default?: unknown;
  minItems?: number;
  additionalProperties?: boolean | ConfigSchemaNode;
  conditional_requirements?: Array<{
    if: Record<string, unknown>;
    then_required: string[];
    note?: string;
  }>;
}

export interface PipelineStepSchemaDefinition {
  step_id: PipelineStepId;
  display_name: string;
  description: string;
  dependencies: PipelineStepId[];
  soft_dependencies?: PipelineStepId[];
  config_required: boolean;
  supports_chunk_filter: boolean;
  step_config_schema: ConfigSchemaNode | null;
  step_config_example: Record<string, unknown> | null;
  notes?: string[];
}

function buildChunkTypesSchema(description: string): ConfigSchemaNode {
  return {
    type: "array",
    description:
      description +
      " Custom chunk types defined in the chunking step's custom_chunk_types are also accepted.",
    minItems: 1,
    items: {
      type: "string",
      enum: [...CHUNK_TYPES],
    },
    default: [...DEFAULT_CHUNK_TYPES],
  };
}

export const PIPELINE_STEP_SCHEMAS: PipelineStepSchemaDefinition[] = [
  {
    step_id: "extraction",
    display_name: "Text Extraction",
    description: "Extracts raw text from documents using Tika. Root step with no dependencies.",
    dependencies: [],
    config_required: false,
    supports_chunk_filter: false,
    step_config_schema: null,
    step_config_example: null,
    notes: [
      "No step_config is needed.",
      "This is normally the first enabled step in a rule.",
    ],
  },
  {
    step_id: "field_extraction",
    display_name: "Field Extraction",
    description: "Uses an LLM to extract structured fields from extracted document text.",
    dependencies: ["extraction"],
    config_required: true,
    supports_chunk_filter: false,
    step_config_schema: {
      type: "object",
      required: ["fields", "max_input_chars"],
      properties: {
        fields: {
          type: "array",
          description: "Structured fields the model should extract.",
          minItems: 1,
          items: {
            type: "object",
            required: ["name", "data_type", "description"],
            properties: {
              name: {
                type: "string",
                description: "Field name used as the output JSON key.",
              },
              data_type: {
                type: "string",
                description: "Value type to extract.",
                enum: ["string", "number", "boolean", "date", "enum"],
              },
              description: {
                type: "string",
                description: "Plain-language instruction describing what should be extracted.",
              },
              enum_options: {
                type: "array",
                description: "Required when data_type is 'enum'. Allowed values plus their meanings.",
                minItems: 1,
                items: {
                  type: "object",
                  required: ["value", "description"],
                  properties: {
                    value: {
                      type: "string",
                      description: "Stored enum value.",
                    },
                    description: {
                      type: "string",
                      description: "Meaning of the enum value.",
                    },
                  },
                },
              },
              stop_values: {
                type: "array",
                description: "Optional. Stops downstream processing when the extracted value matches one of these values.",
                minItems: 1,
                items: {
                  type: "string",
                },
              },
            },
            conditional_requirements: [
              {
                if: { data_type: "enum" },
                then_required: ["enum_options"],
                note: "Enum fields must define their allowed values.",
              },
            ],
          },
        },
        max_input_chars: {
          type: "number",
          description: "Maximum number of extracted-text characters to send to the model.",
        },
        fixed_metadata: {
          type: "object",
          description: "Optional static key-value pairs added to every extraction result.",
          additionalProperties: {
            type: "string",
            description: "Static metadata value.",
          },
        },
      },
    },
    step_config_example: {
      fields: [
        {
          name: "document_type",
          data_type: "enum",
          description: "Type of document",
          enum_options: [
            { value: "contract", description: "Legal contract" },
            { value: "letter", description: "Correspondence" },
          ],
        },
        {
          name: "language",
          data_type: "enum",
          description: "Primary language",
          enum_options: [
            { value: "nl", description: "Dutch" },
            { value: "en", description: "English" },
          ],
          stop_values: ["en"],
        },
        {
          name: "effective_date",
          data_type: "date",
          description: "When the document takes effect",
        },
      ],
      max_input_chars: 8000,
    },
    notes: [
      "Enabled field_extraction should always provide step_config.",
    ],
  },
  {
    step_id: "chunking",
    display_name: "Chunking",
    description:
      "Splits extracted text into chunks for downstream chunk-based steps. " +
      "Supports multiple LLM providers via llm_provider.",
    dependencies: ["extraction"],
    soft_dependencies: ["field_extraction"],
    config_required: false,
    supports_chunk_filter: false,
    step_config_schema: {
      type: "object",
      properties: {
        chunking_mode: {
          type: "string",
          description:
            "Chunking strategy. 'fixed' splits by line count, 'llm' uses an LLM to build a semantic template.",
          enum: ["fixed", "llm"],
          default: "fixed",
        },
        fixed_chunk_lines: {
          type: "number",
          description:
            "Lines per chunk when chunking_mode is 'fixed'. Defaults to 30.",
          default: 30,
        },
        llm_provider: {
          type: "string",
          description:
            "LLM provider to use. 'azure' uses the default Azure OpenAI endpoint (env vars). " +
            "'openai' uses the direct OpenAI API with the selected model and API key env var. " +
            "'qwen' uses the pre-configured RunPod Qwen endpoint (QWEN_* env vars). " +
            "'custom' lets you specify llm_endpoint and llm_model directly.",
          enum: ["azure", "openai", "qwen", "custom"],
          default: "azure",
        },
        llm_model: {
          type: "string",
          description:
            "Override the model name. Optional for 'azure' and 'openai'. Required for 'custom'. " +
            "Optional for 'qwen' (defaults to QWEN_MODEL env var).",
        },
        llm_endpoint: {
          type: "string",
          description:
            "OpenAI-compatible base URL. Required when llm_provider is 'custom'.",
        },
        llm_api_key_env: {
          type: "string",
          description:
            "Name of the environment variable containing the API key for 'openai' or 'custom' providers. " +
            "Not used for 'azure' (which reads AZURE_OPENAI_API_KEY). Defaults to OPENAI_API_KEY.",
          default: "OPENAI_API_KEY",
        },
        reasoning_effort: {
          type: "string",
          description:
            "Reasoning effort level passed to the model. Common OpenAI values are minimal, low, medium, and high; model support varies.",
          enum: ["none", "minimal", "low", "medium", "high", "xhigh"],
        },
        additional_prompt: {
          type: "string",
          description:
            "Extra system-level instruction appended to the chunking prompt.",
        },
        rechunk_additional_prompt: {
          type: "string",
          description:
            "Extra system-level instruction appended only during recursive rechunking.",
        },
        rechunk_llm_mode: {
          type: "string",
          description:
            "Recursive rechunking model strategy. 'same' reuses the initial provider/model. " +
            "'override' lets you pick a separate provider/model path.",
          enum: ["same", "override"],
          default: "same",
        },
        rechunk_llm_provider: {
          type: "string",
          description:
            "Override provider for recursive rechunking when rechunk_llm_mode is 'override'.",
          enum: ["azure", "openai", "qwen", "custom"],
        },
        rechunk_llm_model: {
          type: "string",
          description:
            "Override model for recursive rechunking when rechunk_llm_mode is 'override'.",
        },
        rechunk_llm_endpoint: {
          type: "string",
          description:
            "OpenAI-compatible base URL for recursive rechunking when rechunk_llm_provider is 'custom'.",
        },
        rechunk_llm_api_key_env: {
          type: "string",
          description:
            "Environment variable name containing the API key for recursive rechunking overrides.",
        },
        rechunk_max_chunk_chars: {
          type: "number",
          description:
            "Maximum allowed leaf chunk size in characters before recursive rechunking is triggered.",
          default: 28000,
        },
        rechunk_max_depth: {
          type: "number",
          description:
            "Maximum recursive rechunk depth. Top-level oversize repairs start at depth 0.",
          default: 3,
        },
        rechunk_validation_retries: {
          type: "number",
          description:
            "How many retry rounds recursive rechunking gets after validation feedback.",
          default: 2,
        },
        rechunk_parallelism: {
          type: "number",
          description:
            "Maximum number of independent oversized chunks to rechunk in parallel per frontier.",
          default: 4,
        },
        rechunk_skip_types: {
          type: "array",
          description:
            "Chunk types that should never be recursively rechunked.",
          items: {
            type: "string",
          },
        },
        custom_chunk_types: {
          type: "array",
          description: "Extend or replace default chunk type categories.",
          items: {
            type: "object",
            required: ["name", "description"],
            properties: {
              name: {
                type: "string",
                description: "Chunk type identifier (e.g. 'DEFINITION').",
              },
              description: {
                type: "string",
                description: "What this chunk type represents.",
              },
            },
          },
        },
        custom_presets: {
          type: "array",
          description: "Add custom regex split patterns.",
          items: {
            type: "object",
            required: ["name", "description", "regex"],
            properties: {
              name: {
                type: "string",
                description: "Pattern name (e.g. 'MY_PATTERN').",
              },
              description: {
                type: "string",
                description: "What this pattern matches.",
              },
              regex: {
                type: "string",
                description: "Regex where each match starts a new chunk.",
              },
            },
          },
        },
      },
      conditional_requirements: [
        {
          if: { llm_provider: "custom" },
          then_required: ["llm_endpoint", "llm_model"],
          note: "Custom provider requires an endpoint URL and model name.",
        },
        {
          if: { rechunk_llm_provider: "custom" },
          then_required: ["rechunk_llm_endpoint", "rechunk_llm_model"],
          note: "Custom recursive rechunking provider requires an endpoint URL and model name.",
        },
      ],
    },
    step_config_example: {
      chunking_mode: "llm",
      llm_provider: "openai",
      llm_model: "gpt-5-mini",
      reasoning_effort: "low",
      llm_api_key_env: "OPENAI_API_KEY",
      rechunk_llm_mode: "same",
      rechunk_max_chunk_chars: 28000,
      rechunk_parallelism: 4,
    },
    notes: [
      "No step_config is needed for default behavior (fixed chunking with Azure).",
      "Set llm_provider to 'openai' to call the direct OpenAI API and choose the model in llm_model.",
      "Use llm_api_key_env to point chunking at a specific secret-backed API key env var.",
      "Set llm_provider to 'qwen' to use the RunPod Qwen endpoint without specifying URLs.",
      "Rate limiting is skipped for qwen and custom providers because those endpoints do not expose the Azure-style rate-limit headers used by the worker.",
      "Recursive rechunking defaults to the same provider/model path as the initial chunking call.",
      "Set rechunk_llm_mode to 'override' to route recursive rechunking through a different provider/model path.",
    ],
  },
  {
    step_id: "anonymisation",
    display_name: "Anonymisation",
    description: "Redacts or replaces PII in chunks using regex and LLM-based detection.",
    dependencies: ["chunking"],
    config_required: false,
    supports_chunk_filter: true,
    step_config_schema: {
      type: "object",
      properties: {
        chunk_types: buildChunkTypesSchema(
          "Optional chunk-type filter. When omitted, the default chunk types are used.",
        ),
        mode: {
          type: "string",
          description:
            "Processing mode. document_ciphers keeps stable document-wide ciphers like COMPANY_A. parallel_generic processes chunks independently and replaces entities with bare type labels like COMPANY.",
          enum: [...ANONYMISATION_MODES],
          default: "document_ciphers",
        },
        parallel_workers: {
          type: "number",
          description:
            "Maximum chunk-level parallelism used only when mode is parallel_generic. Defaults to 4 and is capped by the number of eligible chunks.",
          default: 4,
        },
        include_regex: {
          type: "boolean",
          description: "Whether regex-based structured PII redactions should run before LLM extraction.",
          default: true,
        },
        fuzzy_threshold: {
          type: "number",
          description: "Fuzzy-match threshold from 0-100. Higher values require closer text matches.",
          default: 85,
        },
        max_chunk_chars: {
          type: "number",
          description: "Maximum characters sent per LLM sub-chunk before the worker splits oversized inputs.",
          default: 16000,
        },
        overlap_chars: {
          type: "number",
          description: "Neighboring context characters included before and after each chunk for entity extraction.",
          default: 500,
        },
        llm_provider: {
          type: "string",
          description: "LLM provider used for anonymisation extraction.",
          enum: [...LLM_PROVIDERS],
          default: "azure",
        },
        llm_model: {
          type: "string",
          description: "Optional provider-specific model override.",
        },
        llm_endpoint: {
          type: "string",
          description: "Custom or provider-specific endpoint override. Required for custom provider.",
        },
        llm_api_key_env: {
          type: "string",
          description: "Environment variable name containing the provider API key for openai/custom and optional Azure key override.",
        },
        reasoning_effort: {
          type: "string",
          description: "Optional reasoning effort passed through to supported reasoning-capable models.",
          enum: [...REASONING_EFFORTS],
        },
      },
      conditional_requirements: [
        {
          if: { mode: "parallel_generic" },
          then_required: [],
          note: "parallel_workers is optional; when omitted the worker uses a default of 4.",
        },
        {
          if: { llm_provider: "custom" },
          then_required: ["llm_endpoint", "llm_model"],
          note: "Custom provider requires both llm_endpoint and llm_model.",
        },
      ],
    },
    step_config_example: {
      chunk_types: ["CLAUSE", "BODY"],
      mode: "parallel_generic",
      parallel_workers: 4,
      llm_provider: "openai",
      llm_model: "gpt-5-nano",
      llm_api_key_env: "OPENAI_API_KEY",
      include_regex: true,
      fuzzy_threshold: 85,
      max_chunk_chars: 16000,
      overlap_chars: 500,
      reasoning_effort: "low",
    },
    notes: [
      "Default behavior is sequential document-wide anonymisation with stable ciphers such as COMPANY_A.",
      "parallel_generic trades cross-chunk identity consistency for faster chunk-level parallelism and generic labels like COMPANY.",
      "temperature is intentionally unsupported for anonymisation and is rejected by rule validation.",
      "Rate limiting is skipped for qwen and custom providers because those endpoints do not expose the Azure-style rate-limit headers used by the worker.",
    ],
  },
  {
    step_id: "embedding",
    display_name: "Embedding",
    description: "Generates vector embeddings for chunks.",
    dependencies: ["chunking"],
    config_required: false,
    supports_chunk_filter: true,
    step_config_schema: {
      type: "object",
      properties: {
        chunk_types: buildChunkTypesSchema(
          "Optional chunk-type filter. When omitted, the default chunk types are used.",
        ),
      },
    },
    step_config_example: {
      chunk_types: ["CLAUSE", "BODY"],
    },
  },
  {
    step_id: "indexing",
    display_name: "Indexing",
    description: "Builds Elasticsearch documents from chunked content and embeddings.",
    dependencies: ["embedding"],
    soft_dependencies: ["field_extraction", "anonymisation"],
    config_required: true,
    supports_chunk_filter: true,
    step_config_schema: {
      type: "object",
      required: [
        "index_name",
        "metadata_fields",
        "include_field_extraction",
        "breadcrumb_separator",
      ],
      properties: {
        index_name: {
          type: "string",
          description: "Target Elasticsearch index name.",
          pattern: "^[a-z0-9][a-z0-9_-]*$",
        },
        metadata_fields: {
          type: "array",
          description: "Mappings from document metadata columns to Elasticsearch fields.",
          minItems: 0,
          items: {
            type: "object",
            required: ["source", "es_field", "es_type"],
            properties: {
              source: {
                type: "string",
                description: "Source column from document_metadata.",
                enum: [...DOCUMENT_METADATA_COLUMNS],
              },
              es_field: {
                type: "string",
                description: "Field name to write into Elasticsearch.",
              },
              es_type: {
                type: "string",
                description: "Elasticsearch field type.",
                enum: [...ES_FIELD_TYPES],
              },
            },
          },
        },
        include_field_extraction: {
          type: "boolean",
          description: "Whether extracted fields from field_extraction should be included.",
        },
        field_extraction_fields: {
          type: "array",
          description: "Field names from field_extraction to include when include_field_extraction is true.",
          minItems: 1,
          items: {
            type: "string",
          },
        },
        breadcrumb_separator: {
          type: "string",
          description: "Separator used when building hierarchy breadcrumbs.",
          default: " > ",
        },
        chunk_types: buildChunkTypesSchema(
          "Optional chunk-type filter. Match this to embedding.chunk_types to avoid indexing chunks without embeddings.",
        ),
      },
      conditional_requirements: [
        {
          if: { include_field_extraction: true },
          then_required: ["field_extraction_fields"],
          note: "You must specify which extracted fields to include when field extraction output is enabled.",
        },
      ],
    },
    step_config_example: {
      index_name: "contracts-v1",
      metadata_fields: [
        { source: "dossier_name", es_field: "dossier", es_type: "keyword" },
        { source: "create_date", es_field: "created_at", es_type: "date" },
      ],
      include_field_extraction: true,
      field_extraction_fields: ["document_type", "effective_date"],
      breadcrumb_separator: " > ",
      chunk_types: ["CLAUSE", "BODY"],
    },
    notes: [
      "Enabled indexing should always provide step_config.",
    ],
  },
];

export const PIPELINE_STEP_SCHEMAS_BY_ID = Object.fromEntries(
  PIPELINE_STEP_SCHEMAS.map((schema) => [schema.step_id, schema]),
) as Record<PipelineStepId, PipelineStepSchemaDefinition>;

export const PIPELINE_STEP_SCHEMA_RESPONSE = {
  description:
    "Machine-readable per-step configuration schemas for pipeline rules. Use this to discover allowed step_config fields, required properties, defaults, enums, and examples.",
  shared_options: {
    step_ids: [...PIPELINE_STEPS],
    chunk_filterable_steps: [...CHUNK_FILTERABLE_STEPS],
    chunk_types: [...CHUNK_TYPES],
    default_chunk_types: [...DEFAULT_CHUNK_TYPES],
    llm_providers: [...LLM_PROVIDERS],
    anonymisation_modes: [...ANONYMISATION_MODES],
    reasoning_efforts: [...REASONING_EFFORTS],
    indexing_metadata_sources: [...DOCUMENT_METADATA_COLUMNS],
    indexing_es_field_types: [...ES_FIELD_TYPES],
  },
  steps: PIPELINE_STEP_SCHEMAS,
};

export function getPipelineStepSchema(stepId?: string) {
  if (!stepId) {
    return PIPELINE_STEP_SCHEMA_RESPONSE;
  }

  const schema = PIPELINE_STEP_SCHEMAS.find((candidate) => candidate.step_id === stepId);
  return schema ?? null;
}

export function validateRequiredStepConfigs(steps: RuleStep[]): string | null {
  for (const step of steps) {
    const schema = PIPELINE_STEP_SCHEMAS.find((candidate) => candidate.step_id === step.step_id);
    if (!schema || !step.enabled || !schema.config_required) {
      continue;
    }

    if (!step.step_config || typeof step.step_config !== "object") {
      return `Step "${step.step_id}" requires a step_config object when enabled`;
    }
  }

  return null;
}
