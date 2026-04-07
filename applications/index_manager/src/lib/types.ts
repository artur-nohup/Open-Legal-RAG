// ── Pipeline Status (derived from document_step_state) ──

export const PIPELINE_STATUSES = ["unmatched", "processing", "complete", "error", "stopped"] as const;
export type PipelineStatus = (typeof PIPELINE_STATUSES)[number];

// ── Document ──

export interface DocumentRow {
  row_key: string;
  partition_key: string;
  content_id: string | null;
  doc_version: string | null;
  title: string | null;
  blob_name: string | null;
  blob_url: string | null;
  filename: string | null;
  extension: string | null;
  file_size: number | null;
  full_path: string | null;
  dossier_id: string | null;
  dossier_name: string | null;
  dossier_reference: string | null;
  tray_id: string | null;
  tray_name: string | null;
  tray_number: string | null;
  container_id: string | null;
  create_date: string | null;
  modify_date: string | null;
}

// ── API Request/Response ──

export interface DocumentListParams {
  page: number;
  pageSize: number;
  sortField?: string;
  sortDirection?: "asc" | "desc";
  search?: string;
  pipeline_status?: PipelineStatus;
  extension?: string;
  dossier_id?: string;
}

export interface DocumentListResponse {
  data: DocumentRow[];
  total: number;
  page: number;
  pageSize: number;
  totalPages: number;
}

export interface StatsResponse {
  total: number;
  unmatched: number;
  processing: number;
  complete: number;
  error: number;
  stopped: number;
}

export interface FilterOptions {
  extensions: string[];
  dossier_ids: string[];
}

// ── Pipeline Steps ──

export const PIPELINE_STEPS = ["extraction", "field_extraction", "chunking", "anonymisation", "embedding", "indexing"] as const;
export type PipelineStepId = (typeof PIPELINE_STEPS)[number];

// Steps that operate on chunks and support chunk_type filtering
export const CHUNK_FILTERABLE_STEPS = ["embedding", "anonymisation", "indexing"] as const;

export const CHUNK_TYPES = [
  "HEADER",
  "TABLE_OF_CONTENT",
  "HEADING",
  "FOOTER",
  "CLAUSE",
  "BODY",
  "PREAMBLE",
  "DEFINITIONS",
  "SIGNATURE",
  "SCHEDULE",
  "BOILERPLATE",
] as const;
export type ChunkType = (typeof CHUNK_TYPES)[number];

export const DEFAULT_CHUNK_TYPES: ChunkType[] = ["CLAUSE", "BODY"];
export const LLM_PROVIDERS = ["azure", "openai", "qwen", "custom"] as const;
export type LlmProvider = (typeof LLM_PROVIDERS)[number];
export const REASONING_EFFORTS = ["none", "minimal", "low", "medium", "high", "xhigh"] as const;
export type ReasoningEffort = (typeof REASONING_EFFORTS)[number];
export const ANONYMISATION_MODES = ["document_ciphers", "parallel_generic"] as const;
export type AnonymisationMode = (typeof ANONYMISATION_MODES)[number];

export interface RuleStep {
  step_id: string;
  step_config: Record<string, unknown> | null;
  enabled: boolean;
}

export interface PipelineStep {
  step_id: string;
  queue_name: string;
  display_name: string;
  display_order: number;
  is_active: boolean;
}

// ── Field Extraction ──

export interface EnumOption {
  value: string;
  description: string;
}

export interface ExtractionFieldDef {
  name: string;
  data_type: "string" | "number" | "boolean" | "date" | "enum";
  description: string;
  enum_options?: EnumOption[];
  stop_values?: string[];
}

export interface FieldExtractionConfig {
  fields: ExtractionFieldDef[];
  max_input_chars: number;
  fixed_metadata?: Record<string, string>;
}

// ── Indexing ──

export interface IndexingMetadataField {
  source: string;
  es_field: string;
  es_type: string;
}

export interface IndexingConfig {
  index_name: string;
  metadata_fields: IndexingMetadataField[];
  include_field_extraction: boolean;
  field_extraction_fields: string[];
  breadcrumb_separator: string;
  chunk_types: ChunkType[];
}

// ── Chunking ──

export interface CustomChunkType {
  name: string;
  description: string;
}

export interface CustomPreset {
  name: string;
  description: string;
  regex: string;
}

export interface ChunkingConfig {
  llm_provider?: LlmProvider;
  llm_model?: string;
  llm_endpoint?: string;
  llm_api_key_env?: string;
  reasoning_effort?: ReasoningEffort;
  temperature?: number;
  chunking_mode?: "fixed" | "llm";
  additional_prompt?: string;
  rechunk_additional_prompt?: string;
  rechunk_llm_mode?: "same" | "override";
  rechunk_llm_provider?: LlmProvider;
  rechunk_llm_model?: string;
  rechunk_llm_endpoint?: string;
  rechunk_llm_api_key_env?: string;
  rechunk_max_chunk_chars?: number;
  rechunk_max_depth?: number;
  rechunk_validation_retries?: number;
  rechunk_parallelism?: number;
  rechunk_skip_types?: string[];
  custom_chunk_types?: CustomChunkType[];
  custom_presets?: CustomPreset[];
  fixed_chunk_lines?: number;
}

// ── Anonymisation ──

export interface AnonymisationConfig {
  chunk_types?: string[];
  mode?: AnonymisationMode;
  parallel_workers?: number;
  include_regex?: boolean;
  fuzzy_threshold?: number;
  max_chunk_chars?: number;
  overlap_chars?: number;
  llm_provider?: LlmProvider;
  llm_model?: string;
  llm_endpoint?: string;
  llm_api_key_env?: string;
  reasoning_effort?: ReasoningEffort;
}

export const DOCUMENT_METADATA_COLUMNS = [
  "title",
  "dossier_name",
  "dossier_reference",
  "create_date",
  "modify_date",
  "filename",
  "extension",
  "file_size",
  "tray_name",
  "container_id",
] as const;

export const ES_FIELD_TYPES = ["keyword", "text", "date", "integer", "float", "boolean"] as const;

// ── Rules ──

export const RULE_SQL_MODES = ["legacy_where", "select_v1"] as const;
export type RuleSqlMode = (typeof RULE_SQL_MODES)[number];

export interface Rule {
  id: string;
  name: string;
  description: string;
  match_sql: string | null;
  legacy_where_sql: string | null;
  rule_sql_mode: RuleSqlMode;
  manual_migration_required: boolean;
  priority: number;
  steps: RuleStep[];
  active: boolean;
  version_num: number;
  created_at: string;
  updated_at: string;
}

export interface SyncResult {
  new_queued: number;
  already_done: number;
  cancelled: number;
  legacy_blocked: number;
}

export interface RerunRequest {
  rule_id: string;
  step_ids: string[];
}

export interface RerunResult {
  reset_count: number;
}

export interface SyncPreviewResult {
  new_queued: number;
  already_done: number;
  would_cancel: number;
}

export interface RuleVersion {
  version_id: number;
  rule_id: string;
  version_num: number;
  name: string;
  description: string;
  match_sql: string | null;
  legacy_where_sql: string | null;
  rule_sql_mode: RuleSqlMode;
  manual_migration_required: boolean;
  priority: number;
  is_active: boolean;
  steps: RuleStep[];
  created_at: string;
}

// ── Agent Knowledge ──

export const AGENT_KNOWLEDGE_KINDS = ["memory", "suggestion"] as const;
export type AgentKnowledgeKind = (typeof AGENT_KNOWLEDGE_KINDS)[number];

export interface AgentSystemMemory {
  id: number;
  kind: "memory";
  title: string;
  body: string;
  rule_id: string | null;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface AgentOptimizationSuggestion {
  id: number;
  kind: "suggestion";
  title: string;
  problem: string;
  suggestion: string;
  rule_id: string | null;
  status: string;
  created_at: string;
  updated_at: string;
}

export type AgentKnowledgeEntry = AgentSystemMemory | AgentOptimizationSuggestion;

// ── Search System Reviews ──

export const SEARCH_REVIEW_OUTCOMES = [
  "found",
  "partially_found",
  "not_found",
  "blocked",
  "inconclusive",
] as const;
export type SearchReviewOutcome = (typeof SEARCH_REVIEW_OUTCOMES)[number];

export const SEARCH_REVIEW_CATEGORIES = [
  "coverage",
  "ranking",
  "filtering",
  "chunking",
  "metadata",
  "index_selection",
  "freshness",
  "quality",
  "other",
] as const;
export type SearchReviewCategory = (typeof SEARCH_REVIEW_CATEGORIES)[number];

export const SEARCH_REVIEW_SOURCES = ["user", "model"] as const;
export type SearchReviewSource = (typeof SEARCH_REVIEW_SOURCES)[number];

export interface SearchSystemReviewEntry {
  id: number;
  title: string;
  search_goal: string;
  outcome: SearchReviewOutcome;
  primary_target_index: string | null;
  target_indexes: string[];
  categories: SearchReviewCategory[];
  summary: string;
  learnings: string | null;
  missing_or_weaknesses: string | null;
  suggested_changes: string | null;
  remarks: string | null;
  metadata: Record<string, unknown> | null;
  source: SearchReviewSource;
  created_at: string;
  updated_at: string;
}

// ── Search Exclusions ──

export const SEARCH_EXCLUSION_SCOPES = ["document", "chunk"] as const;
export type SearchExclusionScope = (typeof SEARCH_EXCLUSION_SCOPES)[number];

export const SEARCH_EXCLUSION_REASON_KINDS = ["low_quality", "irrelevant"] as const;
export type SearchExclusionReasonKind = (typeof SEARCH_EXCLUSION_REASON_KINDS)[number];

export const SEARCH_DELETE_STATUSES = ["pending", "deleted", "failed"] as const;
export type SearchDeleteStatus = (typeof SEARCH_DELETE_STATUSES)[number];

export const SEARCH_VISIBILITY_STATUSES = ["visible", "partially_excluded", "excluded"] as const;
export type SearchVisibilityStatus = (typeof SEARCH_VISIBILITY_STATUSES)[number];

export interface SearchExclusionEntry {
  id: number;
  row_key: string;
  scope: SearchExclusionScope;
  chunk_index: number | null;
  hierarchy_path_snapshot: string | null;
  reason_kind: SearchExclusionReasonKind;
  reason: string;
  source: "user" | "model";
  query_text: string | null;
  source_index: string | null;
  metadata: Record<string, unknown> | null;
  active: boolean;
  search_delete_status: SearchDeleteStatus;
  search_delete_error: string | null;
  created_at: string;
  updated_at: string;
}

export interface ProblemDocumentSummary {
  row_key: string;
  is_problematic: boolean;
  search_visibility_status: SearchVisibilityStatus;
  problematic_reason_kind: SearchExclusionReasonKind | null;
  excluded_chunk_count: number;
  problematic_updated_at: string | null;
}

export interface SearchDeletionResult {
  attempted: boolean;
  index_name: string | null;
  deleted: number;
  failures: number;
  status: SearchDeleteStatus;
  error: string | null;
}

export const SEARCH_INDEX_DELETE_STATUSES = ["deleted", "failed"] as const;
export type SearchIndexDeleteStatus = (typeof SEARCH_INDEX_DELETE_STATUSES)[number];

export interface SearchIndexDeleteResult {
  attempted: boolean;
  index_name: string;
  existed: boolean;
  acknowledged: boolean | null;
  status: SearchIndexDeleteStatus;
  error: string | null;
}

export interface CreateSearchExclusionResult {
  exclusion: SearchExclusionEntry;
  document_state: ProblemDocumentSummary;
  search_delete: SearchDeletionResult;
}

// ── Rule Validation ──

export interface PipelineStepValidation {
  step_id: string;
  step_display_name: string;
  enabled: boolean;
  shouldRunCount: number;
  doneCount: number;
  errorCount: number;
  stoppedCount: number;
}

export interface PipelineValidationResult {
  ruleId: string;
  ruleName: string;
  totalMatched: number;
  steps: PipelineStepValidation[];
  validatedAt: string;
}

// ── Pipeline Kill Switch ──

export interface PipelineControlState {
  table_present: boolean;
  is_halted: boolean;
  halt_reason: string | null;
  halted_by: string | null;
  halted_at: string | null;
  updated_at: string | null;
}

export interface KillSwitchAppStatus {
  name: string;
  resource_id: string;
  running_status: string | null;
  stopped: boolean;
}

export interface KillSwitchQueueStatus {
  queue_name: string;
  account_name: string;
  exists: boolean;
  approximate_messages: number | null;
}

export interface KillSwitchSqlStatus {
  unfinished_rows: number;
  started_rows: number;
  queued_rows: number;
  pipeline_queue_rows: number;
}

export interface KillSwitchPreview {
  control: PipelineControlState;
  sql: KillSwitchSqlStatus;
  worker_apps: KillSwitchAppStatus[];
  worker_queues: KillSwitchQueueStatus[];
  bridge_signal_queue: KillSwitchQueueStatus | null;
  confirmation_phrase: string;
}

export interface KillSwitchExecuteResult {
  control: PipelineControlState;
  stopped_apps: Array<KillSwitchAppStatus & { stop_result: "stopped" | "already_stopped" }>;
  sql_cleanup: {
    cancelled_rows: number;
    cleared_pipeline_queue_rows: number;
  };
  cleared_queues: KillSwitchQueueStatus[];
  bridge_signal_queue: KillSwitchQueueStatus | null;
  preview: KillSwitchPreview;
}

export interface KillSwitchReleaseResult {
  control: PipelineControlState;
  note: string;
}

// ── Chunks ──

export interface Chunk {
  content: string;
  start_line: number;
  end_line: number;
  depth: number;
  hierarchy_path: string;
  rule_type: string | null;
  pattern_used: string | null;
  chunk_type: string | null;
  children?: Chunk[];
  chunk_index?: number;
}

export interface DocumentChunksResponse {
  chunks: Chunk[];
  template: unknown | null;
  chunk_count: number;
  chunking_mode: "fixed" | "llm";
  completed_at: string;
}

// ── Anonymisation Output ──

export interface AnonymisedChunk {
  content: string;
  chunk_type: string | null;
  chunk_index?: number;
  [key: string]: unknown;
}

export interface DocumentAnonymisationResponse {
  anonymised_chunks: AnonymisedChunk[];
  cipher_map: Record<string, string[]>;
  entity_summary: Record<string, number>;
  total_entities_anonymised: number;
  regex_entities_removed: number;
  llm_entities_extracted: number;
  processing_version: string;
  model: string;
  total_prompt_tokens: number;
  total_completion_tokens: number;
  total_chunk_count: number;
  processed_chunk_count: number;
  overlap_chars: number;
  completed_at: string;
}

// ── Extractions ──

export interface DocumentExtractionResponse {
  extracted_text: string;
  content_length: number;
  extractor_version: string;
  extraction_meta: Record<string, unknown> | null;
  completed_at: string;
}

export interface DocumentFieldExtractionResponse {
  model: string;
  fields: Record<string, unknown>;
  stopped: boolean;
  stop_field: string | null;
  stop_value: string | null;
  input_chars: number;
  prompt_tokens: number;
  completion_tokens: number;
  completed_at: string;
}

export const ALLOWED_SORT_COLUMNS = [
  "row_key",
  "filename",
  "extension",
  "dossier_id",
  "create_date",
  "modify_date",
  "file_size",
  "title",
] as const;
