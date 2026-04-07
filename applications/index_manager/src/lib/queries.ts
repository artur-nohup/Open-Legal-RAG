import { sql, getPool } from "./db";
import { buildChunkTree } from "./chunk-hierarchy";
import { normalizeMatchSqlForExecution } from "./rule-match-sql";
import type {
  DocumentListParams,
  DocumentListResponse,
  StatsResponse,
  FilterOptions,
  PipelineStepValidation,
  DocumentChunksResponse,
  DocumentAnonymisationResponse,
  DocumentFieldExtractionResponse,
  SyncPreviewResult,
} from "./types";
import { ALLOWED_SORT_COLUMNS } from "./types";

// ── Stats (derived from document_step_state) ──

export async function getStats(): Promise<StatsResponse> {
  const pool = await getPool();
  const result = await pool.request().query(`
    WITH doc_status AS (
      SELECT
        dm.row_key,
        CASE
          WHEN NOT EXISTS (
            SELECT 1 FROM document_step_state dss
            WHERE dss.row_key = dm.row_key AND dss.should_run = 1
          ) THEN 'unmatched'
          WHEN EXISTS (
            SELECT 1 FROM document_step_state dss
            WHERE dss.row_key = dm.row_key AND dss.error IS NOT NULL
          ) THEN 'error'
          WHEN EXISTS (
            SELECT 1 FROM document_step_state dss
            WHERE dss.row_key = dm.row_key AND dss.stopped = 1
          ) THEN 'stopped'
          WHEN EXISTS (
            SELECT 1 FROM document_step_state dss
            WHERE dss.row_key = dm.row_key AND dss.should_run = 1
              AND dss.is_done = 0 AND dss.error IS NULL AND dss.stopped = 0
          ) THEN 'processing'
          ELSE 'complete'
        END AS pipeline_status
      FROM document_metadata dm
    )
    SELECT
      COUNT(*) AS total,
      SUM(CASE WHEN pipeline_status = 'unmatched' THEN 1 ELSE 0 END) AS unmatched,
      SUM(CASE WHEN pipeline_status = 'processing' THEN 1 ELSE 0 END) AS processing,
      SUM(CASE WHEN pipeline_status = 'complete' THEN 1 ELSE 0 END) AS complete,
      SUM(CASE WHEN pipeline_status = 'error' THEN 1 ELSE 0 END) AS error,
      SUM(CASE WHEN pipeline_status = 'stopped' THEN 1 ELSE 0 END) AS stopped
    FROM doc_status
  `);
  const row = result.recordset[0];
  return {
    total: row.total,
    unmatched: row.unmatched,
    processing: row.processing,
    complete: row.complete,
    error: row.error,
    stopped: row.stopped,
  };
}

// ── Filter Options ──

export async function getFilterOptions(): Promise<FilterOptions> {
  const pool = await getPool();
  const [extensions, dossierIds] = await Promise.all([
    pool
      .request()
      .query(
        `SELECT DISTINCT extension FROM document_metadata WHERE extension IS NOT NULL AND extension != '' ORDER BY extension`
      ),
    pool
      .request()
      .query(
        `SELECT DISTINCT dossier_id FROM document_metadata WHERE dossier_id IS NOT NULL AND dossier_id != '' ORDER BY dossier_id`
      ),
  ]);
  return {
    extensions: extensions.recordset.map((r) => r.extension),
    dossier_ids: dossierIds.recordset.map((r) => r.dossier_id),
  };
}

// ── Document List ──

function isAllowedSortColumn(col: string): boolean {
  return (ALLOWED_SORT_COLUMNS as readonly string[]).includes(col);
}

export async function listDocuments(
  params: DocumentListParams
): Promise<DocumentListResponse> {
  const pool = await getPool();
  const {
    page,
    pageSize,
    sortField = "row_key",
    sortDirection = "asc",
    search,
    pipeline_status,
    extension,
    dossier_id,
  } = params;

  const whereClauses: string[] = [];

  if (search) {
    whereClauses.push(
      `(dm.filename LIKE @search OR dm.title LIKE @search OR dm.blob_name LIKE @search OR dm.dossier_name LIKE @search)`
    );
  }

  if (extension) {
    whereClauses.push(`dm.extension = @extension`);
  }

  if (dossier_id) {
    whereClauses.push(`dm.dossier_id = @dossier_id`);
  }

  // Pipeline status filter (derived from document_step_state)
  if (pipeline_status) {
    switch (pipeline_status) {
      case "unmatched":
        whereClauses.push(
          `NOT EXISTS (SELECT 1 FROM document_step_state dss WHERE dss.row_key = dm.row_key AND dss.should_run = 1)`
        );
        break;
      case "error":
        whereClauses.push(
          `EXISTS (SELECT 1 FROM document_step_state dss WHERE dss.row_key = dm.row_key AND dss.error IS NOT NULL)`
        );
        break;
      case "stopped":
        whereClauses.push(
          `EXISTS (SELECT 1 FROM document_step_state dss WHERE dss.row_key = dm.row_key AND dss.stopped = 1)`
        );
        break;
      case "processing":
        whereClauses.push(
          `EXISTS (SELECT 1 FROM document_step_state dss WHERE dss.row_key = dm.row_key AND dss.should_run = 1 AND dss.is_done = 0 AND dss.error IS NULL AND dss.stopped = 0)`
        );
        break;
      case "complete":
        whereClauses.push(
          `EXISTS (SELECT 1 FROM document_step_state dss WHERE dss.row_key = dm.row_key AND dss.should_run = 1)`
        );
        whereClauses.push(
          `NOT EXISTS (SELECT 1 FROM document_step_state dss WHERE dss.row_key = dm.row_key AND dss.should_run = 1 AND (dss.is_done = 0 OR dss.error IS NOT NULL OR dss.stopped = 1))`
        );
        break;
    }
  }

  const whereSQL =
    whereClauses.length > 0 ? `WHERE ${whereClauses.join(" AND ")}` : "";

  const safeSortField = isAllowedSortColumn(sortField) ? sortField : "row_key";
  const safeSortDir = sortDirection === "desc" ? "DESC" : "ASC";
  const offset = (page - 1) * pageSize;

  const countQuery = `SELECT COUNT(*) AS total FROM document_metadata dm ${whereSQL}`;
  const dataQuery = `
    SELECT dm.*,
      ext.should_run AS extraction_should, ext.is_done AS extraction_done, ext.error AS extraction_error,
      fe.should_run AS field_extraction_should, fe.is_done AS field_extraction_done, fe.error AS field_extraction_error, fe.stopped AS field_extraction_stopped,
      chu.should_run AS chunking_should, chu.is_done AS chunking_done, chu.error AS chunking_error,
      ano.should_run AS anonymisation_should, ano.is_done AS anonymisation_done, ano.error AS anonymisation_error,
      emb.should_run AS embedding_should, emb.is_done AS embedding_done, emb.error AS embedding_error
    FROM document_metadata dm
    LEFT JOIN document_step_state ext ON dm.row_key = ext.row_key AND ext.step_id = 'extraction'
    LEFT JOIN document_step_state fe ON dm.row_key = fe.row_key AND fe.step_id = 'field_extraction'
    LEFT JOIN document_step_state chu ON dm.row_key = chu.row_key AND chu.step_id = 'chunking'
    LEFT JOIN document_step_state ano ON dm.row_key = ano.row_key AND ano.step_id = 'anonymisation'
    LEFT JOIN document_step_state emb ON dm.row_key = emb.row_key AND emb.step_id = 'embedding'
    ${whereSQL}
    ORDER BY dm.[${safeSortField}] ${safeSortDir}
    OFFSET @offset ROWS FETCH NEXT @pageSize ROWS ONLY
  `;

  const buildRequest = () => {
    const req = pool.request();
    if (search) req.input("search", sql.NVarChar, `%${search}%`);
    if (extension) req.input("extension", sql.NVarChar, extension);
    if (dossier_id) req.input("dossier_id", sql.NVarChar, dossier_id);
    return req;
  };

  const countReq = buildRequest();
  const dataReq = buildRequest();
  dataReq.input("offset", sql.Int, offset);
  dataReq.input("pageSize", sql.Int, pageSize);

  const [countResult, dataResult] = await Promise.all([
    countReq.query(countQuery),
    dataReq.query(dataQuery),
  ]);

  const total = countResult.recordset[0].total;
  return {
    data: dataResult.recordset,
    total,
    page,
    pageSize,
    totalPages: Math.ceil(total / pageSize),
  };
}

// ── Preview Sync (dry-run diff) ──

export async function previewSync(
  matchSql: string,
  steps: { step_id: string; enabled: boolean }[],
): Promise<SyncPreviewResult> {
  const pool = await getPool();

  const enabledSteps = steps.filter((s) => s.enabled).map((s) => s.step_id);
  if (enabledSteps.length === 0) {
    return { new_queued: 0, already_done: 0, would_cancel: 0 };
  }

  const matchReq = pool.request();
  matchReq.input("match_sql", sql.NVarChar, normalizeMatchSqlForExecution(matchSql));
  const matchResult = await matchReq.query(`
    CREATE TABLE #matched_docs (row_key NVARCHAR(100) NOT NULL);
    EXECUTE AS USER = 'rule_validator';
    BEGIN TRY
      INSERT INTO #matched_docs (row_key)
      EXEC sp_executesql @match_sql;
    END TRY
    BEGIN CATCH
      REVERT;
      THROW;
    END CATCH;
    REVERT;
    SELECT DISTINCT row_key FROM #matched_docs;
  `);
  const matchedKeys = new Set(
    matchResult.recordset.map((r: { row_key: string }) => r.row_key)
  );

  let new_queued = 0;
  let already_done = 0;
  let would_cancel = 0;

  // For each enabled step, check existing document_step_state
  for (const stepId of enabledSteps) {
    const stateReq = pool.request();
    stateReq.input("step_id", sql.NVarChar(50), stepId);
    const stateResult = await stateReq.query(`
      SELECT row_key, is_done FROM document_step_state WHERE step_id = @step_id
    `);

    const existingState = new Map<string, boolean>();
    for (const row of stateResult.recordset) {
      existingState.set(row.row_key, !!row.is_done);
    }

    for (const rowKey of matchedKeys) {
      if (existingState.has(rowKey)) {
        if (existingState.get(rowKey)) {
          already_done++;
        }
        // else: already pending, no change counted
      } else {
        new_queued++;
      }
    }

    // Count cancellations: rows in state for this step that are NOT in matched set and not yet done
    for (const [rowKey, isDone] of existingState) {
      if (!matchedKeys.has(rowKey) && !isDone) {
        would_cancel++;
      }
    }
  }

  return { new_queued, already_done, would_cancel };
}

// ── List Rule Documents (using match_sql directly) ──

export async function listRuleDocumentsSql(
  matchSql: string,
  page: number,
  pageSize: number,
  sortField?: string,
  sortDirection?: "asc" | "desc",
  search?: string
): Promise<DocumentListResponse> {
  const pool = await getPool();

  const safeSortField = isAllowedSortColumn(sortField || "row_key")
    ? (sortField || "row_key")
    : "row_key";
  const safeSortDir = sortDirection === "desc" ? "DESC" : "ASC";
  const tieBreakOrder =
    safeSortField === "row_key" ? "" : ", dm.row_key ASC";
  const offset = (page - 1) * pageSize;

  const request = pool.request();
  request.input("match_sql", sql.NVarChar, normalizeMatchSqlForExecution(matchSql));
  request.input("offset", sql.Int, offset);
  request.input("pageSize", sql.Int, pageSize);
  request.input("search", sql.NVarChar, search ? `%${search}%` : null);

  const result = await request.query(`
    SET NOCOUNT ON;

    CREATE TABLE #matched_docs (row_key NVARCHAR(100) NOT NULL);
    CREATE TABLE #matched_distinct (row_key NVARCHAR(100) NOT NULL PRIMARY KEY);
    CREATE TABLE #page (row_key NVARCHAR(100) NOT NULL PRIMARY KEY);

    EXECUTE AS USER = 'rule_validator';
    BEGIN TRY
      INSERT INTO #matched_docs (row_key)
      EXEC sp_executesql @match_sql;
    END TRY
    BEGIN CATCH
      REVERT;
      THROW;
    END CATCH;
    REVERT;

    INSERT INTO #matched_distinct (row_key)
    SELECT DISTINCT row_key
    FROM #matched_docs;

    INSERT INTO #page (row_key)
    SELECT dm.row_key
    FROM #matched_distinct md
    INNER JOIN document_metadata dm ON dm.row_key = md.row_key
    WHERE (
      @search IS NULL
      OR dm.filename LIKE @search
      OR dm.title LIKE @search
      OR dm.blob_name LIKE @search
      OR dm.dossier_name LIKE @search
    )
    ORDER BY dm.[${safeSortField}] ${safeSortDir}${tieBreakOrder}
    OFFSET @offset ROWS FETCH NEXT @pageSize ROWS ONLY;

    SELECT COUNT(*) AS total
    FROM #matched_distinct md
    INNER JOIN document_metadata dm ON dm.row_key = md.row_key
    WHERE (
      @search IS NULL
      OR dm.filename LIKE @search
      OR dm.title LIKE @search
      OR dm.blob_name LIKE @search
      OR dm.dossier_name LIKE @search
    );

    SELECT dm.*,
      ext.should_run AS extraction_should, ext.is_done AS extraction_done, ext.error AS extraction_error,
      fe.should_run AS field_extraction_should, fe.is_done AS field_extraction_done, fe.error AS field_extraction_error, fe.stopped AS field_extraction_stopped,
      chu.should_run AS chunking_should, chu.is_done AS chunking_done, chu.error AS chunking_error,
      ano.should_run AS anonymisation_should, ano.is_done AS anonymisation_done, ano.error AS anonymisation_error,
      emb.should_run AS embedding_should, emb.is_done AS embedding_done, emb.error AS embedding_error
    FROM #page pk
    INNER JOIN document_metadata dm ON dm.row_key = pk.row_key
    LEFT JOIN document_step_state ext ON dm.row_key = ext.row_key AND ext.step_id = 'extraction'
    LEFT JOIN document_step_state fe ON dm.row_key = fe.row_key AND fe.step_id = 'field_extraction'
    LEFT JOIN document_step_state chu ON dm.row_key = chu.row_key AND chu.step_id = 'chunking'
    LEFT JOIN document_step_state ano ON dm.row_key = ano.row_key AND ano.step_id = 'anonymisation'
    LEFT JOIN document_step_state emb ON dm.row_key = emb.row_key AND emb.step_id = 'embedding'
    ORDER BY dm.[${safeSortField}] ${safeSortDir};
  `);

  const recordsets = result.recordsets as sql.IRecordSet<Record<string, unknown>>[];
  const totalRow = recordsets[0]?.[0] as { total?: number } | undefined;
  const total = totalRow?.total ?? 0;
  const rows = (recordsets[1] ?? []) as unknown as DocumentListResponse["data"];
  return {
    data: rows,
    total,
    page,
    pageSize,
    totalPages: Math.ceil(total / pageSize),
  };
}

// ── Validate Rule (Pipeline) ──
// Validates document_step_state for a given rule_id

export async function validateRulePipeline(
  ruleId: string
): Promise<{
  totalMatched: number;
  steps: PipelineStepValidation[];
}> {
  const pool = await getPool();
  const request = pool.request();
  request.input("rule_id", sql.UniqueIdentifier, ruleId);

  // Get count of documents affected by this rule
  const countResult = await request.query(`
    SELECT COUNT(DISTINCT row_key) AS total FROM document_step_state WHERE rule_id = @rule_id
  `);
  const totalMatched = countResult.recordset[0].total ?? 0;

  // Get per-step aggregation
  const stepRequest = pool.request();
  stepRequest.input("rule_id", sql.UniqueIdentifier, ruleId);
  const stepResult = await stepRequest.query(`
    SELECT
      dss.step_id,
      COALESCE(ps.display_name, dss.step_id) AS display_name,
      SUM(CASE WHEN dss.should_run = 1 THEN 1 ELSE 0 END) AS should_run_count,
      SUM(CASE WHEN dss.is_done = 1 THEN 1 ELSE 0 END) AS done_count,
      SUM(CASE WHEN dss.error IS NOT NULL THEN 1 ELSE 0 END) AS error_count,
      SUM(CASE WHEN dss.stopped = 1 THEN 1 ELSE 0 END) AS stopped_count
    FROM document_step_state dss
    LEFT JOIN pipeline_steps ps ON dss.step_id = ps.step_id
    WHERE dss.rule_id = @rule_id
    GROUP BY dss.step_id, ps.display_name, ps.display_order
    ORDER BY COALESCE(ps.display_order, 999)
  `);

  // Also get the rule's configured steps to know which are enabled
  const ruleStepRequest = pool.request();
  ruleStepRequest.input("rule_id", sql.UniqueIdentifier, ruleId);
  const ruleStepResult = await ruleStepRequest.query(`
    SELECT step_id, enabled FROM pipeline_rule_steps WHERE rule_id = @rule_id
  `);
  const enabledSteps = new Map(
    ruleStepResult.recordset.map((row) => [String(row.step_id), row.enabled === true || row.enabled === 1])
  );

  const steps: PipelineStepValidation[] = stepResult.recordset.map((row) => ({
    step_id: row.step_id,
    step_display_name: row.display_name,
    enabled: enabledSteps.get(String(row.step_id)) ?? false,
    shouldRunCount: row.should_run_count ?? 0,
    doneCount: row.done_count ?? 0,
    errorCount: row.error_count ?? 0,
    stoppedCount: row.stopped_count ?? 0,
  }));

  return { totalMatched, steps };
}

// ── Document Extraction ──

export async function getDocumentExtraction(
  rowKey: string
): Promise<import("./types").DocumentExtractionResponse | null> {
  const pool = await getPool();
  const request = pool.request();
  request.input("row_key", sql.NVarChar, rowKey);
  const result = await request.query(
    `SELECT extracted_text, content_length, extractor_version, extraction_meta, completed_at
     FROM extraction_outputs WHERE row_key = @row_key`
  );
  if (result.recordset.length === 0) return null;
  const row = result.recordset[0];
  return {
    extracted_text: row.extracted_text,
    content_length: row.content_length,
    extractor_version: row.extractor_version,
    extraction_meta: row.extraction_meta ? JSON.parse(row.extraction_meta) : null,
    completed_at: row.completed_at,
  };
}

// ── Document Field Extraction ──

export async function getDocumentFieldExtraction(
  rowKey: string
): Promise<DocumentFieldExtractionResponse | null> {
  const pool = await getPool();
  const request = pool.request();
  request.input("row_key", sql.NVarChar, rowKey);
  const result = await request.query(
    `SELECT model, fields, stopped, stop_field, stop_value,
            input_chars, prompt_tokens, completion_tokens, completed_at
     FROM field_extraction_outputs WHERE row_key = @row_key`
  );
  if (result.recordset.length === 0) return null;
  const row = result.recordset[0];
  return {
    model: row.model,
    fields: JSON.parse(row.fields),
    stopped: !!row.stopped,
    stop_field: row.stop_field,
    stop_value: row.stop_value,
    input_chars: row.input_chars,
    prompt_tokens: row.prompt_tokens,
    completion_tokens: row.completion_tokens,
    completed_at: row.completed_at,
  };
}

// ── Document Chunks ──

export async function getDocumentChunks(
  rowKey: string
): Promise<DocumentChunksResponse | null> {
  const pool = await getPool();
  const runReq = pool.request();
  runReq.input("row_key", sql.NVarChar, rowKey);
  const runResult = await runReq.query(
    `SELECT chunk_count, chunking_mode, template, completed_at
     FROM chunking_runs WHERE row_key = @row_key`
  );
  if (runResult.recordset.length === 0) return null;
  const run = runResult.recordset[0];

  const chunkReq = pool.request();
  chunkReq.input("row_key", sql.NVarChar, rowKey);
  const chunkResult = await chunkReq.query(
    `SELECT chunk_index, content, chunk_type, hierarchy_path, depth,
            start_line, end_line, rule_type, pattern_used
     FROM chunking_outputs WHERE row_key = @row_key ORDER BY chunk_index`
  );

  const flatChunks = chunkResult.recordset.map(
    (row: {
      chunk_index: number | null;
      content: string;
      chunk_type: string | null;
      hierarchy_path: string;
      depth: number;
      start_line: number;
      end_line: number;
      rule_type: string | null;
      pattern_used: string | null;
    }) => ({
      content: row.content,
      start_line: row.start_line,
      end_line: row.end_line,
      depth: row.depth,
      hierarchy_path: row.hierarchy_path,
      rule_type: row.rule_type,
      pattern_used: row.pattern_used,
      chunk_type: row.chunk_type,
      chunk_index: row.chunk_index ?? undefined,
    })
  );

  return {
    chunks: buildChunkTree(flatChunks),
    template: run.template ? JSON.parse(run.template) : null,
    chunk_count: run.chunk_count,
    chunking_mode: run.chunking_mode,
    completed_at: run.completed_at,
  };
}

// ── Document Anonymisation ──

export async function getDocumentAnonymisation(
  rowKey: string
): Promise<DocumentAnonymisationResponse | null> {
  const pool = await getPool();
  const runReq = pool.request();
  runReq.input("row_key", sql.NVarChar, rowKey);
  const runResult = await runReq.query(
    `SELECT cipher_map, entity_summary, total_entities_anonymised,
            regex_entities_removed, llm_entities_extracted,
            processed_chunk_count, total_chunk_count,
            total_prompt_tokens, total_completion_tokens,
            overlap_chars, model, processing_version, completed_at
     FROM anonymisation_runs WHERE row_key = @row_key`
  );
  if (runResult.recordset.length === 0) return null;
  const run = runResult.recordset[0];

  const chunkReq = pool.request();
  chunkReq.input("row_key", sql.NVarChar, rowKey);
  const chunkResult = await chunkReq.query(
    `SELECT chunk_index, content, chunk_type, chunk_index_original
     FROM anonymisation_outputs WHERE row_key = @row_key ORDER BY chunk_index`
  );
  return {
    anonymised_chunks: chunkResult.recordset.map((r: { content: string; chunk_type: string | null; chunk_index: number; chunk_index_original: number | null }) => ({
      content: r.content,
      chunk_type: r.chunk_type,
      chunk_index: r.chunk_index_original ?? r.chunk_index,
    })),
    cipher_map: run.cipher_map ? JSON.parse(run.cipher_map) : {},
    entity_summary: run.entity_summary ? JSON.parse(run.entity_summary) : {},
    total_entities_anonymised: run.total_entities_anonymised,
    regex_entities_removed: run.regex_entities_removed,
    llm_entities_extracted: run.llm_entities_extracted,
    processing_version: run.processing_version,
    model: run.model,
    total_prompt_tokens: run.total_prompt_tokens,
    total_completion_tokens: run.total_completion_tokens,
    total_chunk_count: run.total_chunk_count,
    processed_chunk_count: run.processed_chunk_count,
    overlap_chars: run.overlap_chars,
    completed_at: run.completed_at,
  };
}
