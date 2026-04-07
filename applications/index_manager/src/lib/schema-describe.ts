import { getPool, sql } from "./db";

export const SCHEMA_SCOPES = ["tables", "table", "column"] as const;
export type SchemaScope = (typeof SCHEMA_SCOPES)[number];

export const SCHEMA_DETAILS = ["names", "basic", "full"] as const;
export type SchemaDetail = (typeof SCHEMA_DETAILS)[number];

export const SCHEMA_SUBSETS = ["auto_join", "pipeline", "all"] as const;
export type SchemaSubset = (typeof SCHEMA_SUBSETS)[number];

const DEFAULT_LIMIT = 25;
const MAX_LIMIT = 200;
const CACHE_TTL_MS = 5 * 60 * 1000;

type KnownObjectInfo = {
  alias?: string;
  grain?: string;
  join_key?: string;
  relation_to_documents?: string;
  auto_join?: boolean;
  pipeline?: boolean;
  notes?: string;
};

type CachedValue<T> = {
  expires_at: number;
  value: T;
};

export type SchemaObjectSummary = {
  schema_name: string;
  object_name: string;
  full_name: string;
  object_kind: "table" | "view";
  column_count: number;
  alias: string | null;
  grain: string | null;
  join_key: string | null;
  relation_to_documents: string | null;
  auto_join: boolean;
  pipeline: boolean;
  notes: string | null;
};

export type SchemaColumnSummary = {
  ordinal_position: number;
  column_name: string;
  data_type: string;
  is_nullable: boolean;
  flags: string[];
  default_definition: string | null;
  foreign_key_target: string | null;
};

export type DescribeSchemaInput = {
  scope: SchemaScope;
  detail: SchemaDetail;
  subset: SchemaSubset;
  table?: string;
  column?: string;
  search?: string;
  limit?: number;
};

export type DescribeSchemaTablesResult = {
  scope: "tables";
  detail: SchemaDetail;
  subset: SchemaSubset;
  search: string | null;
  total_count: number;
  count: number;
  truncated: boolean;
  objects: SchemaObjectSummary[];
};

export type DescribeSchemaTableResult = {
  scope: "table";
  detail: SchemaDetail;
  subset: SchemaSubset;
  object: SchemaObjectSummary;
  columns: SchemaColumnSummary[];
};

export type DescribeSchemaColumnResult = {
  scope: "column";
  detail: SchemaDetail;
  subset: SchemaSubset;
  object: SchemaObjectSummary;
  column: SchemaColumnSummary;
};

export type DescribeSchemaResult =
  | DescribeSchemaTablesResult
  | DescribeSchemaTableResult
  | DescribeSchemaColumnResult;

const KNOWN_OBJECTS: Record<string, KnownObjectInfo> = {
  document_metadata: {
    alias: "dm",
    grain: "document",
    join_key: "row_key",
    relation_to_documents: "base",
    auto_join: true,
    pipeline: true,
  },
  document_metadata_all: {
    grain: "document",
    join_key: "row_key",
    relation_to_documents: "base",
    pipeline: true,
    notes: "Not used by auto-JOIN mode.",
  },
  document_system_state: {
    alias: "sys",
    grain: "document",
    join_key: "row_key",
    relation_to_documents: "1:1",
    auto_join: true,
    pipeline: true,
  },
  extraction_outputs: {
    alias: "eo",
    grain: "document",
    join_key: "row_key",
    relation_to_documents: "1:1",
    auto_join: true,
    pipeline: true,
  },
  field_extraction_outputs: {
    alias: "feo",
    grain: "document",
    join_key: "row_key",
    relation_to_documents: "1:1",
    auto_join: true,
    pipeline: true,
  },
  chunking_runs: {
    alias: "cr",
    grain: "document",
    join_key: "row_key",
    relation_to_documents: "1:1",
    auto_join: true,
    pipeline: true,
  },
  chunking_outputs: {
    grain: "chunk",
    join_key: "row_key + chunk_index",
    relation_to_documents: "1:N",
    pipeline: true,
  },
  embedding_runs: {
    alias: "er",
    grain: "document",
    join_key: "row_key",
    relation_to_documents: "1:1",
    auto_join: true,
    pipeline: true,
  },
  embedding_outputs: {
    grain: "chunk",
    join_key: "row_key + chunk_index",
    relation_to_documents: "1:N",
    pipeline: true,
  },
  anonymisation_runs: {
    alias: "ar",
    grain: "document",
    join_key: "row_key",
    relation_to_documents: "1:1",
    auto_join: true,
    pipeline: true,
  },
  anonymisation_outputs: {
    grain: "chunk",
    join_key: "row_key + chunk_index",
    relation_to_documents: "1:N",
    pipeline: true,
  },
  indexing_outputs: {
    alias: "io",
    grain: "document",
    join_key: "row_key",
    relation_to_documents: "1:1",
    auto_join: true,
    pipeline: true,
  },
  pipeline_rules: {
    grain: "rule",
    join_key: "rule_id",
    relation_to_documents: "n/a",
    pipeline: true,
  },
  pipeline_rule_steps: {
    grain: "rule-step",
    join_key: "rule_id + step_id",
    relation_to_documents: "n/a",
    pipeline: true,
  },
  pipeline_rule_versions: {
    grain: "rule-version",
    join_key: "rule_id + version_num",
    relation_to_documents: "n/a",
    pipeline: true,
  },
  pipeline_steps: {
    grain: "step",
    join_key: "step_id",
    relation_to_documents: "n/a",
    pipeline: true,
  },
  pipeline_step_dependencies: {
    grain: "step-dependency",
    join_key: "step_id + depends_on_step_id",
    relation_to_documents: "n/a",
    pipeline: true,
  },
  document_step_state: {
    grain: "document-step",
    join_key: "row_key + step_id",
    relation_to_documents: "1:N",
    pipeline: true,
  },
  pipeline_queue: {
    grain: "queue-item",
    join_key: "queue_id",
    relation_to_documents: "1:N",
    pipeline: true,
  },
  agent_system_memories: {
    grain: "knowledge-entry",
    join_key: "memory_id",
    relation_to_documents: "n/a",
    pipeline: true,
  },
  agent_optimization_suggestions: {
    grain: "knowledge-entry",
    join_key: "suggestion_id",
    relation_to_documents: "n/a",
    pipeline: true,
  },
};

let objectsCache: CachedValue<SchemaObjectSummary[]> | null = null;
const columnsCache = new Map<string, CachedValue<SchemaColumnSummary[]>>();

export async function describeSchema(args: DescribeSchemaInput): Promise<DescribeSchemaResult> {
  const detail = args.detail;
  const subset = args.subset;

  if (args.scope === "tables") {
    const limit = normalizeLimit(args.limit);
    const objects = await getFilteredObjects(subset, args.search);
    return {
      scope: "tables",
      detail,
      subset,
      search: args.search?.trim() || null,
      total_count: objects.length,
      count: Math.min(objects.length, limit),
      truncated: objects.length > limit,
      objects: objects.slice(0, limit),
    };
  }

  if (!args.table?.trim()) {
    throw new Error("table is required when scope is 'table' or 'column'");
  }

  const object = await resolveObject(args.table, subset);
  const columns = await getColumns(object.schema_name, object.object_name);

  if (args.scope === "table") {
    return {
      scope: "table",
      detail,
      subset,
      object,
      columns,
    };
  }

  if (!args.column?.trim()) {
    throw new Error("column is required when scope is 'column'");
  }

  const column = resolveColumn(columns, args.column);
  return {
    scope: "column",
    detail,
    subset,
    object,
    column,
  };
}

async function getFilteredObjects(subset: SchemaSubset, search?: string): Promise<SchemaObjectSummary[]> {
  const all = await getObjects();
  const query = search?.trim().toLowerCase();

  return all
    .filter((item) => matchesSubset(item, subset))
    .filter((item) => {
      if (!query) return true;
      return item.object_name.toLowerCase().includes(query) || item.full_name.toLowerCase().includes(query);
    })
    .sort(compareObjects);
}

async function resolveObject(input: string, subset: SchemaSubset): Promise<SchemaObjectSummary> {
  const { schemaName, objectName } = parseObjectName(input);
  const objects = await getFilteredObjects(subset, undefined);

  const matches = objects.filter((item) => {
    if (schemaName) {
      return item.schema_name.toLowerCase() === schemaName && item.object_name.toLowerCase() === objectName;
    }
    return item.object_name.toLowerCase() === objectName || item.full_name.toLowerCase() === objectName;
  });

  if (matches.length === 1) {
    return matches[0];
  }

  if (matches.length === 0) {
    throw new Error(`No schema object found for "${input}" within subset "${subset}"`);
  }

  throw new Error(
    `Ambiguous table "${input}". Use one of: ${matches.map((item) => item.full_name).join(", ")}`
  );
}

function resolveColumn(columns: SchemaColumnSummary[], input: string): SchemaColumnSummary {
  const normalized = input.trim().toLowerCase();
  const matches = columns.filter((column) => column.column_name.toLowerCase() === normalized);

  if (matches.length === 1) {
    return matches[0];
  }

  if (matches.length === 0) {
    throw new Error(`No column "${input}" found`);
  }

  throw new Error(`Ambiguous column "${input}"`);
}

async function getObjects(): Promise<SchemaObjectSummary[]> {
  const cached = readCache(objectsCache);
  if (cached) {
    return cached;
  }

  const pool = await getPool();
  const result = await pool.request().query(`
    SELECT
      s.name AS schema_name,
      o.name AS object_name,
      CASE WHEN o.type = 'U' THEN 'table' ELSE 'view' END AS object_kind,
      COUNT(c.column_id) AS column_count
    FROM sys.objects o
    INNER JOIN sys.schemas s ON s.schema_id = o.schema_id
    LEFT JOIN sys.columns c ON c.object_id = o.object_id
    WHERE o.type IN ('U', 'V')
      AND o.is_ms_shipped = 0
    GROUP BY s.name, o.name, o.type
  `);

  const objects = result.recordset.map((row) => enrichObject(row));
  writeCache("objects", objects);
  return objects;
}

async function getColumns(schemaName: string, objectName: string): Promise<SchemaColumnSummary[]> {
  const cacheKey = `${schemaName.toLowerCase()}.${objectName.toLowerCase()}`;
  const cached = readCache(columnsCache.get(cacheKey) ?? null);
  if (cached) {
    return cached;
  }

  const pool = await getPool();
  const request = pool.request();
  request.input("schema_name", sql.NVarChar(128), schemaName);
  request.input("object_name", sql.NVarChar(128), objectName);

  const result = await request.query(`
    WITH obj AS (
      SELECT o.object_id
      FROM sys.objects o
      INNER JOIN sys.schemas s ON s.schema_id = o.schema_id
      WHERE s.name = @schema_name
        AND o.name = @object_name
        AND o.type IN ('U', 'V')
    ),
    indexed_columns AS (
      SELECT DISTINCT ic.object_id, ic.column_id
      FROM sys.index_columns ic
      INNER JOIN sys.indexes i
        ON i.object_id = ic.object_id
       AND i.index_id = ic.index_id
      WHERE i.is_hypothetical = 0
    ),
    pk_columns AS (
      SELECT DISTINCT ic.object_id, ic.column_id
      FROM sys.key_constraints kc
      INNER JOIN sys.index_columns ic
        ON ic.object_id = kc.parent_object_id
       AND ic.index_id = kc.unique_index_id
      WHERE kc.type = 'PK'
    )
    SELECT
      c.column_id AS ordinal_position,
      c.name AS column_name,
      t.name AS type_name,
      c.max_length,
      c.precision,
      c.scale,
      c.is_nullable,
      c.is_identity,
      c.is_computed,
      CAST(CASE WHEN pk.object_id IS NULL THEN 0 ELSE 1 END AS bit) AS is_primary_key,
      CAST(CASE WHEN fk.parent_column_id IS NULL THEN 0 ELSE 1 END AS bit) AS is_foreign_key,
      CAST(CASE WHEN ix.object_id IS NULL THEN 0 ELSE 1 END AS bit) AS is_indexed,
      dc.definition AS default_definition,
      ref_schema.name AS foreign_schema_name,
      ref_object.name AS foreign_object_name,
      ref_column.name AS foreign_column_name
    FROM obj
    INNER JOIN sys.columns c ON c.object_id = obj.object_id
    INNER JOIN sys.types t
      ON t.user_type_id = c.user_type_id
    LEFT JOIN sys.default_constraints dc
      ON dc.parent_object_id = c.object_id
     AND dc.parent_column_id = c.column_id
    LEFT JOIN pk_columns pk
      ON pk.object_id = c.object_id
     AND pk.column_id = c.column_id
    LEFT JOIN sys.foreign_key_columns fk
      ON fk.parent_object_id = c.object_id
     AND fk.parent_column_id = c.column_id
    LEFT JOIN sys.objects ref_object
      ON ref_object.object_id = fk.referenced_object_id
    LEFT JOIN sys.schemas ref_schema
      ON ref_schema.schema_id = ref_object.schema_id
    LEFT JOIN sys.columns ref_column
      ON ref_column.object_id = fk.referenced_object_id
     AND ref_column.column_id = fk.referenced_column_id
    LEFT JOIN indexed_columns ix
      ON ix.object_id = c.object_id
     AND ix.column_id = c.column_id
    ORDER BY c.column_id ASC
  `);

  const columns = result.recordset.map((row) => ({
    ordinal_position: Number(row.ordinal_position),
    column_name: String(row.column_name),
    data_type: formatSqlType({
      type_name: String(row.type_name),
      max_length: Number(row.max_length),
      precision: Number(row.precision),
      scale: Number(row.scale),
    }),
    is_nullable: Boolean(row.is_nullable),
    flags: buildFlags(row),
    default_definition: row.default_definition ? String(row.default_definition) : null,
    foreign_key_target:
      row.foreign_schema_name && row.foreign_object_name && row.foreign_column_name
        ? `${row.foreign_schema_name}.${row.foreign_object_name}.${row.foreign_column_name}`
        : null,
  }));

  writeCache(cacheKey, columns, columnsCache);
  return columns;
}

function enrichObject(row: Record<string, unknown>): SchemaObjectSummary {
  const schemaName = String(row.schema_name);
  const objectName = String(row.object_name);
  const info = getKnownObjectInfo(schemaName, objectName);

  return {
    schema_name: schemaName,
    object_name: objectName,
    full_name: `${schemaName}.${objectName}`,
    object_kind: row.object_kind === "view" ? "view" : "table",
    column_count: Number(row.column_count),
    alias: info.alias ?? null,
    grain: info.grain ?? null,
    join_key: info.join_key ?? null,
    relation_to_documents: info.relation_to_documents ?? null,
    auto_join: Boolean(info.auto_join),
    pipeline: Boolean(info.pipeline),
    notes: info.notes ?? null,
  };
}

function getKnownObjectInfo(schemaName: string, objectName: string): KnownObjectInfo {
  const qualified = KNOWN_OBJECTS[`${schemaName.toLowerCase()}.${objectName.toLowerCase()}`];
  if (qualified) {
    return qualified;
  }
  return KNOWN_OBJECTS[objectName.toLowerCase()] ?? {};
}

function matchesSubset(item: SchemaObjectSummary, subset: SchemaSubset): boolean {
  if (subset === "all") return true;
  if (subset === "auto_join") return item.auto_join;
  return item.pipeline;
}

function compareObjects(a: SchemaObjectSummary, b: SchemaObjectSummary): number {
  const aPriority = a.auto_join ? 0 : a.pipeline ? 1 : 2;
  const bPriority = b.auto_join ? 0 : b.pipeline ? 1 : 2;
  if (aPriority !== bPriority) {
    return aPriority - bPriority;
  }
  return a.full_name.localeCompare(b.full_name);
}

function parseObjectName(input: string): { schemaName?: string; objectName: string } {
  const cleaned = input
    .trim()
    .replace(/\[([^\]]+)\]/g, "$1")
    .replace(/"/g, "");

  const parts = cleaned.split(".").map((part) => part.trim()).filter(Boolean);
  if (parts.length === 0) {
    throw new Error("table cannot be empty");
  }
  if (parts.length === 1) {
    return { objectName: parts[0].toLowerCase() };
  }

  const [schemaName, objectName] = parts.slice(-2);
  return {
    schemaName: schemaName.toLowerCase(),
    objectName: objectName.toLowerCase(),
  };
}

function normalizeLimit(limit?: number): number {
  if (!Number.isFinite(limit)) {
    return DEFAULT_LIMIT;
  }
  return Math.min(Math.max(Math.trunc(limit as number), 1), MAX_LIMIT);
}

function readCache<T>(entry: CachedValue<T> | null): T | null {
  if (!entry) return null;
  if (entry.expires_at < Date.now()) return null;
  return entry.value;
}

function writeCache<T>(key: string, value: T, target?: Map<string, CachedValue<T>>): void {
  const entry = {
    value,
    expires_at: Date.now() + CACHE_TTL_MS,
  };
  if (target) {
    target.set(key, entry);
    return;
  }
  objectsCache = entry as CachedValue<SchemaObjectSummary[]>;
}

function formatSqlType(row: {
  type_name: string;
  max_length: number;
  precision: number;
  scale: number;
}): string {
  const type = row.type_name.toLowerCase();

  if (["varchar", "char", "varbinary", "binary"].includes(type)) {
    return `${type}(${row.max_length === -1 ? "max" : row.max_length})`;
  }

  if (["nvarchar", "nchar"].includes(type)) {
    const size = row.max_length === -1 ? "max" : String(row.max_length / 2);
    return `${type}(${size})`;
  }

  if (["decimal", "numeric"].includes(type)) {
    return `${type}(${row.precision},${row.scale})`;
  }

  if (["datetime2", "datetimeoffset", "time"].includes(type)) {
    return `${type}(${row.scale})`;
  }

  return type;
}

function buildFlags(row: Record<string, unknown>): string[] {
  const flags: string[] = [];
  if (row.is_primary_key) flags.push("pk");
  if (row.is_foreign_key) flags.push("fk");
  if (row.is_indexed) flags.push("ix");
  if (row.is_identity) flags.push("identity");
  if (row.is_computed) flags.push("computed");
  return flags;
}
