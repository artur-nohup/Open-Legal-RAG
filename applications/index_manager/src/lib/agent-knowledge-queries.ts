import { getPool, sql } from "./db";
import type {
  AgentKnowledgeEntry,
  AgentKnowledgeKind,
  AgentOptimizationSuggestion,
  AgentSystemMemory,
} from "./types";

type KnowledgeTableConfig = {
  table: string;
  idColumn: string;
  selectSql: string;
  searchableColumns: string[];
  mutableFields: string[];
};

const KNOWLEDGE_CONFIG: Record<AgentKnowledgeKind, KnowledgeTableConfig> = {
  memory: {
    table: "agent_system_memories",
    idColumn: "memory_id",
    selectSql: `
      SELECT
        memory_id AS id,
        CAST('memory' AS NVARCHAR(20)) AS kind,
        title,
        body,
        rule_id,
        status,
        created_at,
        updated_at
      FROM agent_system_memories
    `,
    searchableColumns: ["title", "body"],
    mutableFields: ["title", "body", "rule_id", "status"],
  },
  suggestion: {
    table: "agent_optimization_suggestions",
    idColumn: "suggestion_id",
    selectSql: `
      SELECT
        suggestion_id AS id,
        CAST('suggestion' AS NVARCHAR(20)) AS kind,
        title,
        problem,
        suggestion,
        rule_id,
        status,
        created_at,
        updated_at
      FROM agent_optimization_suggestions
    `,
    searchableColumns: ["title", "problem", "suggestion"],
    mutableFields: ["title", "problem", "suggestion", "rule_id", "status"],
  },
};

export async function listAgentKnowledge(params: {
  kind: AgentKnowledgeKind;
  search?: string;
  rule_id?: string;
  status?: string;
  limit?: number;
}): Promise<AgentKnowledgeEntry[]> {
  const { kind, search, rule_id, status } = params;
  const limit = Math.min(Math.max(params.limit ?? 50, 1), 200);
  const config = KNOWLEDGE_CONFIG[kind];
  const pool = await getPool();
  const request = pool.request();
  request.input("limit", sql.Int, limit);
  request.input("rule_id", sql.UniqueIdentifier, rule_id ?? null);
  request.input("status", sql.NVarChar(50), status ?? null);
  request.input("search", sql.NVarChar(4000), search ?? null);

  const where: string[] = ["1=1"];
  if (rule_id) where.push("rule_id = @rule_id");
  if (status) where.push("status = @status");
  if (search) {
    where.push(`FREETEXT((${config.searchableColumns.join(", ")}), @search)`);
  }

  const result = await request.query(`
    SELECT TOP (@limit) *
    FROM (
      ${config.selectSql}
    ) src
    WHERE ${where.join(" AND ")}
    ORDER BY updated_at DESC, id DESC
  `);

  return result.recordset.map(rowToKnowledgeEntry);
}

export async function getAgentKnowledge(
  kind: AgentKnowledgeKind,
  id: number
): Promise<AgentKnowledgeEntry | null> {
  const config = KNOWLEDGE_CONFIG[kind];
  const pool = await getPool();
  const request = pool.request();
  request.input("id", sql.BigInt, id);
  const result = await request.query(`
    SELECT *
    FROM (
      ${config.selectSql}
    ) src
    WHERE id = @id
  `);

  if (result.recordset.length === 0) return null;
  return rowToKnowledgeEntry(result.recordset[0]);
}

export async function createAgentKnowledge(input: {
  kind: AgentKnowledgeKind;
  title: string;
  body?: string;
  problem?: string;
  suggestion?: string;
  rule_id?: string | null;
  status?: string;
}): Promise<AgentKnowledgeEntry> {
  const pool = await getPool();

  if (input.kind === "memory") {
    const request = pool.request();
    request.input("title", sql.NVarChar(200), input.title);
    request.input("body", sql.NVarChar, input.body ?? "");
    request.input("rule_id", sql.UniqueIdentifier, input.rule_id ?? null);
    request.input("status", sql.NVarChar(50), input.status ?? "active");
    const result = await request.query(`
      INSERT INTO agent_system_memories (title, body, rule_id, status)
      OUTPUT INSERTED.memory_id AS id
      VALUES (@title, @body, @rule_id, @status)
    `);
    return (await getAgentKnowledge("memory", Number(result.recordset[0].id)))!;
  }

  const request = pool.request();
  request.input("title", sql.NVarChar(200), input.title);
  request.input("problem", sql.NVarChar, input.problem ?? "");
  request.input("suggestion", sql.NVarChar, input.suggestion ?? "");
  request.input("rule_id", sql.UniqueIdentifier, input.rule_id ?? null);
  request.input("status", sql.NVarChar(50), input.status ?? "open");
  const result = await request.query(`
    INSERT INTO agent_optimization_suggestions (title, problem, suggestion, rule_id, status)
    OUTPUT INSERTED.suggestion_id AS id
    VALUES (@title, @problem, @suggestion, @rule_id, @status)
  `);
  return (await getAgentKnowledge("suggestion", Number(result.recordset[0].id)))!;
}

export async function updateAgentKnowledge(
  kind: AgentKnowledgeKind,
  id: number,
  updates: Partial<{
    title: string;
    body: string;
    problem: string;
    suggestion: string;
    rule_id: string | null;
    status: string;
  }>
): Promise<AgentKnowledgeEntry | null> {
  const config = KNOWLEDGE_CONFIG[kind];
  const pool = await getPool();
  const request = pool.request();
  request.input("id", sql.BigInt, id);

  const setClauses: string[] = [];
  for (const field of config.mutableFields) {
    if (!(field in updates)) continue;
    setClauses.push(`${field} = @${field}`);
    if (field === "rule_id") {
      request.input(field, sql.UniqueIdentifier, updates.rule_id ?? null);
    } else if (field === "title") {
      request.input(field, sql.NVarChar(200), (updates as Record<string, unknown>)[field] ?? null);
    } else if (field === "status") {
      request.input(field, sql.NVarChar(50), (updates as Record<string, unknown>)[field] ?? null);
    } else {
      request.input(field, sql.NVarChar, (updates as Record<string, unknown>)[field] ?? null);
    }
  }

  if (setClauses.length === 0) {
    return getAgentKnowledge(kind, id);
  }

  setClauses.push("updated_at = SYSDATETIMEOFFSET()");
  await request.query(`
    UPDATE ${config.table}
    SET ${setClauses.join(", ")}
    WHERE ${config.idColumn} = @id
  `);

  return getAgentKnowledge(kind, id);
}

export async function deleteAgentKnowledge(kind: AgentKnowledgeKind, id: number): Promise<boolean> {
  const config = KNOWLEDGE_CONFIG[kind];
  const pool = await getPool();
  const request = pool.request();
  request.input("id", sql.BigInt, id);
  const result = await request.query(`
    DELETE FROM ${config.table}
    WHERE ${config.idColumn} = @id
  `);
  return result.rowsAffected[0] > 0;
}

function rowToKnowledgeEntry(row: Record<string, unknown>): AgentKnowledgeEntry {
  const base = {
    id: Number(row.id),
    rule_id: row.rule_id ? String(row.rule_id) : null,
    status: String(row.status ?? ""),
    created_at: row.created_at instanceof Date ? row.created_at.toISOString() : String(row.created_at),
    updated_at: row.updated_at instanceof Date ? row.updated_at.toISOString() : String(row.updated_at),
  };

  if (row.kind === "memory") {
    const entry: AgentSystemMemory = {
      ...base,
      kind: "memory",
      title: String(row.title ?? ""),
      body: String(row.body ?? ""),
    };
    return entry;
  }

  const entry: AgentOptimizationSuggestion = {
    ...base,
    kind: "suggestion",
    title: String(row.title ?? ""),
    problem: String(row.problem ?? ""),
    suggestion: String(row.suggestion ?? ""),
  };
  return entry;
}
