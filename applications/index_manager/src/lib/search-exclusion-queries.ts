import type { Transaction } from "mssql";
import { getPool, sql } from "./db";
import { deleteSearchContent } from "./search-index-client";
import type {
  CreateSearchExclusionResult,
  ProblemDocumentSummary,
  SearchDeletionResult,
  SearchExclusionEntry,
  SearchExclusionReasonKind,
  SearchExclusionScope,
} from "./types";

type CreateSearchExclusionInput = {
  row_key: string;
  scope: SearchExclusionScope;
  reason_kind: SearchExclusionReasonKind;
  reason: string;
  chunk_index?: number | null;
  hierarchy_path_snapshot?: string | null;
  query_text?: string | null;
  source_index?: string | null;
  metadata?: Record<string, unknown> | null;
  source?: "user" | "model";
};

export async function createSearchExclusion(
  input: CreateSearchExclusionInput
): Promise<CreateSearchExclusionResult> {
  const rowKey = input.row_key.trim();
  const reason = input.reason.trim();
  const hierarchyPathSnapshot = normalizeOptionalString(input.hierarchy_path_snapshot);
  const queryText = normalizeOptionalString(input.query_text);
  const sourceIndex = normalizeOptionalString(input.source_index);
  const metadata = input.metadata && Object.keys(input.metadata).length > 0 ? input.metadata : null;
  const source = input.source ?? "user";

  if (!rowKey) {
    throw new Error("row_key is required");
  }
  if (!reason) {
    throw new Error("reason is required");
  }
  if (!sourceIndex) {
    throw new Error("source_index is required");
  }
  if (input.scope === "chunk" && (input.chunk_index === undefined || input.chunk_index === null)) {
    throw new Error("chunk_index is required for chunk exclusions");
  }
  if (
    input.chunk_index !== undefined &&
    input.chunk_index !== null &&
    (!Number.isInteger(input.chunk_index) || input.chunk_index < 0)
  ) {
    throw new Error("chunk_index must be a non-negative integer");
  }

  const pool = await getPool();
  const transaction = pool.transaction();
  let committed = false;
  await transaction.begin();

  try {
    await assertDocumentExists(transaction, rowKey);

    if (input.scope === "chunk") {
      await assertChunkExists(transaction, rowKey, input.chunk_index!);
    }

    const exclusion = await upsertActiveExclusion(transaction, {
      row_key: rowKey,
      scope: input.scope,
      reason_kind: input.reason_kind,
      reason,
      chunk_index: input.scope === "chunk" ? input.chunk_index! : null,
      hierarchy_path_snapshot: hierarchyPathSnapshot,
      query_text: queryText,
      source_index: sourceIndex,
      metadata,
      source,
    });

    const documentState = await refreshProblemDocumentState(transaction, rowKey);
    const resolvedIndexName = sourceIndex;

    await transaction.commit();
    committed = true;

    let searchDelete: SearchDeletionResult;
    try {
      searchDelete = await deleteSearchContent({
        indexName: resolvedIndexName,
        rowKey,
        scope: input.scope,
        chunkIndex: input.scope === "chunk" ? input.chunk_index! : null,
      });
    } catch (error) {
      searchDelete = {
        attempted: resolvedIndexName !== null,
        index_name: resolvedIndexName,
        deleted: 0,
        failures: 1,
        status: "failed",
        error: error instanceof Error ? error.message : String(error),
      };
    }

    const finalizedExclusion = await updateSearchDeleteStatus(exclusion.id, searchDelete);

    return {
      exclusion: finalizedExclusion,
      document_state: documentState,
      search_delete: searchDelete,
    };
  } catch (error) {
    if (!committed) {
      await transaction.rollback();
    }
    throw error;
  }
}

async function assertDocumentExists(transaction: Transaction, rowKey: string): Promise<void> {
  const request = transaction.request();
  request.input("row_key", sql.NVarChar(100), rowKey);
  const result = await request.query(`
    IF OBJECT_ID('document_metadata_all', 'U') IS NOT NULL
    BEGIN
      SELECT TOP 1 row_key
      FROM document_metadata_all
      WHERE row_key = @row_key;
    END
    ELSE
    BEGIN
      SELECT TOP 1 row_key
      FROM document_metadata
      WHERE row_key = @row_key;
    END
  `);

  if (result.recordset.length === 0) {
    throw new Error(`Document '${rowKey}' was not found`);
  }
}

async function assertChunkExists(
  transaction: Transaction,
  rowKey: string,
  chunkIndex: number
): Promise<void> {
  const request = transaction.request();
  request.input("row_key", sql.NVarChar(100), rowKey);
  request.input("chunk_index", sql.Int, chunkIndex);
  const result = await request.query(`
    SELECT TOP 1 1 AS found
    FROM (
      SELECT row_key, chunk_index FROM anonymisation_outputs
      UNION ALL
      SELECT row_key, chunk_index FROM chunking_outputs
    ) src
    WHERE src.row_key = @row_key
      AND src.chunk_index = @chunk_index
  `);

  if (result.recordset.length === 0) {
    throw new Error(`Chunk '${rowKey}:${chunkIndex}' was not found`);
  }
}

async function upsertActiveExclusion(
  transaction: Transaction,
  input: Required<Omit<CreateSearchExclusionInput, "source_index" | "query_text" | "metadata" | "hierarchy_path_snapshot" | "chunk_index">> & {
    chunk_index: number | null;
    hierarchy_path_snapshot: string | null;
    query_text: string | null;
    source_index: string;
    metadata: Record<string, unknown> | null;
  }
): Promise<SearchExclusionEntry> {
  const request = transaction.request();
  request.input("row_key", sql.NVarChar(100), input.row_key);
  request.input("scope", sql.NVarChar(20), input.scope);
  request.input("chunk_index", sql.Int, input.chunk_index);
  request.input("hierarchy_path_snapshot", sql.NVarChar(1000), input.hierarchy_path_snapshot);
  request.input("reason_kind", sql.NVarChar(40), input.reason_kind);
  request.input("reason", sql.NVarChar, input.reason);
  request.input("source", sql.NVarChar(20), input.source);
  request.input("query_text", sql.NVarChar(4000), input.query_text);
  request.input("source_index", sql.NVarChar(255), input.source_index);
  request.input("metadata_json", sql.NVarChar, input.metadata ? JSON.stringify(input.metadata) : null);

  const result = await request.query(`
    SET NOCOUNT ON;

    DECLARE @updated TABLE (
      exclusion_id BIGINT,
      row_key NVARCHAR(100),
      exclusion_scope NVARCHAR(20),
      chunk_index INT,
      hierarchy_path_snapshot NVARCHAR(1000),
      reason_kind NVARCHAR(40),
      reason NVARCHAR(MAX),
      source NVARCHAR(20),
      query_text NVARCHAR(4000),
      source_index NVARCHAR(255),
      metadata_json NVARCHAR(MAX),
      active BIT,
      search_delete_status NVARCHAR(20),
      search_delete_error NVARCHAR(MAX),
      created_at DATETIMEOFFSET,
      updated_at DATETIMEOFFSET
    );

    UPDATE TOP (1) document_search_exclusions
    SET
      hierarchy_path_snapshot = @hierarchy_path_snapshot,
      reason_kind = @reason_kind,
      reason = @reason,
      source = @source,
      query_text = @query_text,
      source_index = @source_index,
      metadata_json = @metadata_json,
      active = 1,
      search_delete_status = 'pending',
      search_delete_error = NULL,
      updated_at = SYSDATETIMEOFFSET()
    OUTPUT
      INSERTED.exclusion_id,
      INSERTED.row_key,
      INSERTED.exclusion_scope,
      INSERTED.chunk_index,
      INSERTED.hierarchy_path_snapshot,
      INSERTED.reason_kind,
      INSERTED.reason,
      INSERTED.source,
      INSERTED.query_text,
      INSERTED.source_index,
      INSERTED.metadata_json,
      INSERTED.active,
      INSERTED.search_delete_status,
      INSERTED.search_delete_error,
      INSERTED.created_at,
      INSERTED.updated_at
    INTO @updated
    WHERE row_key = @row_key
      AND source_index = @source_index
      AND exclusion_scope = @scope
      AND active = 1
      AND (
        (@scope = 'document' AND chunk_index IS NULL)
        OR (@scope = 'chunk' AND chunk_index = @chunk_index)
      );

    IF NOT EXISTS (SELECT 1 FROM @updated)
    BEGIN
      INSERT INTO document_search_exclusions (
        row_key,
        exclusion_scope,
        chunk_index,
        hierarchy_path_snapshot,
        reason_kind,
        reason,
        source,
        query_text,
        source_index,
        metadata_json
      )
      OUTPUT
        INSERTED.exclusion_id,
        INSERTED.row_key,
        INSERTED.exclusion_scope,
        INSERTED.chunk_index,
        INSERTED.hierarchy_path_snapshot,
        INSERTED.reason_kind,
        INSERTED.reason,
        INSERTED.source,
        INSERTED.query_text,
        INSERTED.source_index,
        INSERTED.metadata_json,
        INSERTED.active,
        INSERTED.search_delete_status,
        INSERTED.search_delete_error,
        INSERTED.created_at,
        INSERTED.updated_at
      INTO @updated
      VALUES (
        @row_key,
        @scope,
        @chunk_index,
        @hierarchy_path_snapshot,
        @reason_kind,
        @reason,
        @source,
        @query_text,
        @source_index,
        @metadata_json
      );
    END;

    SELECT TOP 1 *
    FROM @updated;
  `);

  return rowToSearchExclusionEntry(result.recordset[0]);
}

async function refreshProblemDocumentState(
  transaction: Transaction,
  rowKey: string
): Promise<ProblemDocumentSummary> {
  const request = transaction.request();
  request.input("row_key", sql.NVarChar(100), rowKey);

  const result = await request.query(`
    SET NOCOUNT ON;

    MERGE document_system_state AS target
    USING (SELECT @row_key AS row_key) AS source
      ON target.row_key = source.row_key
    WHEN NOT MATCHED THEN
      INSERT (row_key) VALUES (source.row_key);

    DECLARE @has_document_exclusion BIT = 0;
    DECLARE @excluded_chunk_count INT = 0;
    DECLARE @problematic_reason_kind NVARCHAR(40) = NULL;

    SELECT
      @has_document_exclusion = CASE
        WHEN EXISTS (
          SELECT 1
          FROM document_search_exclusions
          WHERE row_key = @row_key
            AND active = 1
            AND exclusion_scope = 'document'
            AND source_index IS NOT NULL
        ) THEN 1
        ELSE 0
      END,
      @excluded_chunk_count = (
        SELECT COUNT(*)
        FROM document_search_exclusions
        WHERE row_key = @row_key
          AND active = 1
          AND exclusion_scope = 'chunk'
          AND source_index IS NOT NULL
      );

    SELECT TOP 1
      @problematic_reason_kind = reason_kind
    FROM document_search_exclusions
    WHERE row_key = @row_key
      AND active = 1
      AND source_index IS NOT NULL
    ORDER BY
      CASE WHEN exclusion_scope = 'document' THEN 0 ELSE 1 END,
      updated_at DESC,
      exclusion_id DESC;

    UPDATE document_system_state
    SET
      is_problematic = CASE
        WHEN @has_document_exclusion = 1 OR @excluded_chunk_count > 0 THEN 1
        ELSE 0
      END,
      search_visibility_status = CASE
        WHEN @has_document_exclusion = 1 THEN 'excluded'
        WHEN @excluded_chunk_count > 0 THEN 'partially_excluded'
        ELSE 'visible'
      END,
      problematic_reason_kind = @problematic_reason_kind,
      excluded_chunk_count = @excluded_chunk_count,
      problematic_updated_at = CASE
        WHEN @has_document_exclusion = 1 OR @excluded_chunk_count > 0
          THEN SYSDATETIMEOFFSET()
        ELSE NULL
      END
    WHERE row_key = @row_key;

    SELECT
      row_key,
      CAST(is_problematic AS BIT) AS is_problematic,
      search_visibility_status,
      problematic_reason_kind,
      excluded_chunk_count,
      problematic_updated_at
    FROM document_system_state
    WHERE row_key = @row_key;
  `);

  return rowToProblemDocumentSummary(result.recordset[0]);
}

async function updateSearchDeleteStatus(
  exclusionId: number,
  deletion: SearchDeletionResult
): Promise<SearchExclusionEntry> {
  const pool = await getPool();
  const request = pool.request();
  request.input("exclusion_id", sql.BigInt, exclusionId);
  request.input("search_delete_status", sql.NVarChar(20), deletion.status);
  request.input("search_delete_error", sql.NVarChar, deletion.error);

  const result = await request.query(`
    UPDATE document_search_exclusions
    SET
      search_delete_status = @search_delete_status,
      search_delete_error = @search_delete_error,
      updated_at = SYSDATETIMEOFFSET()
    OUTPUT
      INSERTED.exclusion_id,
      INSERTED.row_key,
      INSERTED.exclusion_scope,
      INSERTED.chunk_index,
      INSERTED.hierarchy_path_snapshot,
      INSERTED.reason_kind,
      INSERTED.reason,
      INSERTED.source,
      INSERTED.query_text,
      INSERTED.source_index,
      INSERTED.metadata_json,
      INSERTED.active,
      INSERTED.search_delete_status,
      INSERTED.search_delete_error,
      INSERTED.created_at,
      INSERTED.updated_at
    WHERE exclusion_id = @exclusion_id
  `);

  return rowToSearchExclusionEntry(result.recordset[0]);
}

function rowToSearchExclusionEntry(row: Record<string, unknown>): SearchExclusionEntry {
  return {
    id: Number(row.exclusion_id),
    row_key: String(row.row_key ?? ""),
    scope: String(row.exclusion_scope ?? "") as SearchExclusionEntry["scope"],
    chunk_index:
      row.chunk_index === null || row.chunk_index === undefined ? null : Number(row.chunk_index),
    hierarchy_path_snapshot: row.hierarchy_path_snapshot ? String(row.hierarchy_path_snapshot) : null,
    reason_kind: String(row.reason_kind ?? "") as SearchExclusionEntry["reason_kind"],
    reason: String(row.reason ?? ""),
    source: String(row.source ?? "user") as SearchExclusionEntry["source"],
    query_text: row.query_text ? String(row.query_text) : null,
    source_index: row.source_index ? String(row.source_index) : null,
    metadata: parseMetadata(row.metadata_json),
    active: !!row.active,
    search_delete_status: String(row.search_delete_status ?? "pending") as SearchExclusionEntry["search_delete_status"],
    search_delete_error: row.search_delete_error ? String(row.search_delete_error) : null,
    created_at:
      row.created_at instanceof Date ? row.created_at.toISOString() : String(row.created_at ?? ""),
    updated_at:
      row.updated_at instanceof Date ? row.updated_at.toISOString() : String(row.updated_at ?? ""),
  };
}

function rowToProblemDocumentSummary(row: Record<string, unknown>): ProblemDocumentSummary {
  return {
    row_key: String(row.row_key ?? ""),
    is_problematic: !!row.is_problematic,
    search_visibility_status: String(row.search_visibility_status ?? "visible") as ProblemDocumentSummary["search_visibility_status"],
    problematic_reason_kind: row.problematic_reason_kind
      ? (String(row.problematic_reason_kind) as ProblemDocumentSummary["problematic_reason_kind"])
      : null,
    excluded_chunk_count: Number(row.excluded_chunk_count ?? 0),
    problematic_updated_at: row.problematic_updated_at
      ? row.problematic_updated_at instanceof Date
        ? row.problematic_updated_at.toISOString()
        : String(row.problematic_updated_at)
      : null,
  };
}

function normalizeOptionalString(value: string | null | undefined): string | null {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  return trimmed ? trimmed : null;
}

function parseMetadata(value: unknown): Record<string, unknown> | null {
  if (!value || typeof value !== "string") return null;

  try {
    const parsed = JSON.parse(value) as Record<string, unknown>;
    return parsed && typeof parsed === "object" ? parsed : null;
  } catch {
    return null;
  }
}
