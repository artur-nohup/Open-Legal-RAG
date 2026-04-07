import sql from "mssql";
import {
  DEFAULT_SQL_CONNECTION_TIMEOUT_MS,
  DEFAULT_SQL_REQUEST_TIMEOUT_MS,
  toUserFacingSqlTimeoutError,
} from "./sql-timeouts";

function parseBoolean(value: string | undefined, defaultValue: boolean): boolean {
  if (!value) return defaultValue;
  return value.toLowerCase() === "true";
}

function parsePositiveInt(value: string | undefined, defaultValue: number): number {
  const parsed = Number.parseInt(value || "", 10);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : defaultValue;
}

function parseConnectionTimeoutMs(value: string | undefined): number | null {
  const parsedSeconds = Number.parseInt(value || "", 10);
  if (!Number.isFinite(parsedSeconds) || parsedSeconds <= 0) {
    return null;
  }

  return parsedSeconds * 1000;
}

const defaultRequestTimeoutMs = parsePositiveInt(
  process.env.MSSQL_REQUEST_TIMEOUT_MS,
  DEFAULT_SQL_REQUEST_TIMEOUT_MS
);
const defaultConnectionTimeoutMs = parsePositiveInt(
  process.env.MSSQL_CONNECTION_TIMEOUT_MS,
  DEFAULT_SQL_CONNECTION_TIMEOUT_MS
);

function parseSqlConnectionString(connectionString: string): sql.config {
  const pairs = connectionString
    .split(";")
    .map((entry) => entry.trim())
    .filter(Boolean)
    .reduce<Record<string, string>>((acc, entry) => {
      const separatorIndex = entry.indexOf("=");
      if (separatorIndex === -1) return acc;

      const key = entry.slice(0, separatorIndex).trim().toLowerCase();
      const value = entry.slice(separatorIndex + 1).trim();
      acc[key] = value;
      return acc;
    }, {});

  const serverValue =
    pairs.server || pairs["data source"] || process.env.MSSQL_HOST || "localhost";
  const normalizedServer = serverValue.replace(/^tcp:/i, "");
  const [server, serverPort] = normalizedServer.split(",", 2);

  return {
    server,
    port: parseInt(
      serverPort || pairs.port || pairs["tcp port"] || process.env.MSSQL_PORT || "1433",
      10
    ),
    database:
      pairs["initial catalog"] ||
      pairs.database ||
      process.env.MSSQL_DATABASE ||
      "datamanager",
    user: pairs["user id"] || pairs.uid || process.env.MSSQL_USER || "sa",
    password: pairs.password || pairs.pwd || process.env.MSSQL_PASSWORD || "",
    requestTimeout: defaultRequestTimeoutMs,
    connectionTimeout:
      parseConnectionTimeoutMs(pairs["connection timeout"] || pairs["connect timeout"]) ||
      defaultConnectionTimeoutMs,
    options: {
      encrypt: parseBoolean(
        pairs.encrypt || process.env.MSSQL_ENCRYPT,
        true
      ),
      trustServerCertificate: parseBoolean(
        pairs.trustservercertificate || process.env.MSSQL_TRUST_SERVER_CERTIFICATE,
        false
      ),
    },
    pool: {
      max: 10,
      min: 0,
      idleTimeoutMillis: 30000,
    },
  };
}

const config: sql.config = process.env.SQL_CONNECTION_STRING
  ? parseSqlConnectionString(process.env.SQL_CONNECTION_STRING)
  : {
      server: process.env.MSSQL_HOST || "localhost",
      port: parseInt(process.env.MSSQL_PORT || "1433", 10),
      database: process.env.MSSQL_DATABASE || "datamanager",
      user: process.env.MSSQL_USER || "sa",
      password: process.env.MSSQL_PASSWORD || "",
      requestTimeout: defaultRequestTimeoutMs,
      connectionTimeout: defaultConnectionTimeoutMs,
      options: {
        encrypt: process.env.MSSQL_ENCRYPT !== "false",
        trustServerCertificate:
          process.env.MSSQL_TRUST_SERVER_CERTIFICATE === "true",
      },
      pool: {
        max: 10,
        min: 0,
        idleTimeoutMillis: 30000,
      },
    };

let pool: sql.ConnectionPool | null = null;

export async function getPool(): Promise<sql.ConnectionPool> {
  if (pool && pool.connected) {
    return pool;
  }

  try {
    pool = await new sql.ConnectionPool(config).connect();
    return pool;
  } catch (error) {
    throw toUserFacingSqlTimeoutError(error);
  }
}

export { sql };
