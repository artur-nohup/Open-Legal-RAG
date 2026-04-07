import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import type { StreamableHTTPServerTransport } from "@modelcontextprotocol/sdk/server/streamableHttp.js";
import { getEsClient } from "./es-client.js";
import { IndexManagerClient } from "./index-manager-client.js";
import { discoverIndexSchema, discoverIndexDescription, discoverIndex } from "./tools/discover-index.js";
import { searchSchema, searchDescription, search } from "./tools/search.js";
import { exploreChunksSchema, exploreChunksDescription, exploreChunks } from "./tools/explore-chunks.js";
import {
  markSearchExclusionBaseSchema,
  markSearchExclusionSchema,
  markSearchExclusionDescription,
  markSearchExclusion,
} from "./tools/mark-search-exclusion.js";
import {
  saveSearchReviewBaseSchema,
  saveSearchReviewSchema,
  saveSearchReviewDescription,
  saveSearchReview,
} from "./tools/save-search-review.js";

// ES client is created lazily on first tool call (so server starts without credentials)
function es() {
  return getEsClient();
}

function indexManager() {
  return new IndexManagerClient();
}

/** Create a new McpServer with all tools registered (one per session). */
function createMcpServer(): McpServer {
  const srv = new McpServer({ name: "search-interface", version: "1.0.0" });

  srv.tool("discover_index", discoverIndexDescription, discoverIndexSchema.shape, async (args) => {
    try {
      return await discoverIndex(es(), discoverIndexSchema.parse(args));
    } catch (e) {
      return {
        content: [{ type: "text" as const, text: `Error: ${e instanceof Error ? e.message : String(e)}` }],
        isError: true,
      };
    }
  });

  srv.tool("search", searchDescription, searchSchema.shape, async (args) => {
    try {
      return await search(es(), searchSchema.parse(args));
    } catch (e) {
      return {
        content: [{ type: "text" as const, text: `Error: ${e instanceof Error ? e.message : String(e)}` }],
        isError: true,
      };
    }
  });

  srv.tool("explore_chunks", exploreChunksDescription, exploreChunksSchema.shape, async (args) => {
    try {
      return await exploreChunks(es(), exploreChunksSchema.parse(args));
    } catch (e) {
      return {
        content: [{ type: "text" as const, text: `Error: ${e instanceof Error ? e.message : String(e)}` }],
        isError: true,
      };
    }
  });

  srv.tool(
    "mark_search_exclusion",
    markSearchExclusionDescription,
    markSearchExclusionBaseSchema.shape,
    async (args) => {
      try {
        return await markSearchExclusion(indexManager(), markSearchExclusionSchema.parse(args));
      } catch (e) {
        return {
          content: [{ type: "text" as const, text: `Error: ${e instanceof Error ? e.message : String(e)}` }],
          isError: true,
        };
      }
    }
  );

  srv.tool("save_search_review", saveSearchReviewDescription, saveSearchReviewBaseSchema.shape, async (args) => {
    try {
      return await saveSearchReview(indexManager(), saveSearchReviewSchema.parse(args));
    } catch (e) {
      return {
        content: [{ type: "text" as const, text: `Error: ${e instanceof Error ? e.message : String(e)}` }],
        isError: true,
      };
    }
  });

  return srv;
}

// Auth
import type { IncomingMessage, ServerResponse } from "node:http";
import { verifyToken, AuthError, getProtectedResourceMetadata } from "./auth.js";
import {
  handleAuthServerMetadata,
  handleRegister,
  handleAuthorize,
  handleCallback,
  handleToken,
} from "./oauth-proxy.js";

function setCorsHeaders(req: IncomingMessage, res: ServerResponse) {
  const origin = req.headers.origin;
  if (origin) {
    res.setHeader("Access-Control-Allow-Origin", origin);
    res.setHeader("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS");
    res.setHeader("Access-Control-Allow-Headers", "Content-Type, Accept, Authorization, Mcp-Session-Id, Mcp-Protocol-Version, Last-Event-ID");
    res.setHeader("Access-Control-Expose-Headers", "Mcp-Session-Id, Content-Type");
    res.setHeader("Access-Control-Allow-Credentials", "true");
  }
}

async function checkAuth(req: IncomingMessage, res: ServerResponse): Promise<boolean> {
  const auth = req.headers.authorization;

  // Static token — checked first so non-technical users can use a permanent token
  const staticToken = process.env.MCP_AUTH_TOKEN;
  if (staticToken && auth === `Bearer ${staticToken}`) return true;

  // JWT validation (Entra ID)
  if (process.env.ENTRA_TENANT_ID && process.env.ENTRA_CLIENT_ID) {
    if (auth?.startsWith("Bearer ")) {
      try {
        await verifyToken(req);
        return true;
      } catch (e) {
        const status = e instanceof AuthError ? e.status : 401;
        const message = e instanceof Error ? e.message : "Unauthorized";
        const host = req.headers.host || "localhost";
        res.writeHead(status, {
          "Content-Type": "application/json",
          "WWW-Authenticate": `Bearer resource_metadata="https://${host}/.well-known/oauth-protected-resource"`,
        });
        res.end(JSON.stringify({ error: message }));
        return false;
      }
    }
    // No Bearer header at all — return 401 with discovery hint
    const host = req.headers.host || "localhost";
    res.writeHead(401, {
      "Content-Type": "application/json",
      "WWW-Authenticate": `Bearer resource_metadata="https://${host}/.well-known/oauth-protected-resource"`,
    });
    res.end(JSON.stringify({ error: "Missing Bearer token" }));
    return false;
  }

  // No auth configured = open (stdio mode, local dev)
  return true;
}

// Start transport
async function main() {
  const httpPort = process.env.MCP_HTTP_PORT ? parseInt(process.env.MCP_HTTP_PORT, 10) : null;

  if (httpPort) {
    const { StreamableHTTPServerTransport } = await import("@modelcontextprotocol/sdk/server/streamableHttp.js");
    const { createServer } = await import("node:http");
    const { randomUUID } = await import("node:crypto");

    const transports = new Map<string, StreamableHTTPServerTransport>();

    const httpServer = createServer(async (req, res) => {
      const url = new URL(req.url || "/", `http://localhost:${httpPort}`);

      // CORS — required for browser-based clients (MCP Inspector)
      setCorsHeaders(req, res);
      if (req.method === "OPTIONS") {
        res.writeHead(204);
        res.end();
        return;
      }

      // Health endpoint is unauthenticated (for Container Apps probes)
      if (url.pathname === "/health") {
        res.writeHead(200, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ status: "ok" }));
        return;
      }

      // ── OAuth discovery & proxy (all unauthenticated) ──────────────
      const host = req.headers.host || `localhost:${httpPort}`;
      const proto = req.headers["x-forwarded-proto"] || "https";
      const baseUrl = `${proto}://${host}`;

      if (url.pathname === "/.well-known/oauth-protected-resource") {
        res.writeHead(200, { "Content-Type": "application/json" });
        res.end(JSON.stringify(getProtectedResourceMetadata(baseUrl)));
        return;
      }
      if (url.pathname === "/.well-known/oauth-authorization-server") {
        handleAuthServerMetadata(req, res);
        return;
      }
      if (url.pathname === "/oauth/register" && req.method === "POST") {
        await handleRegister(req, res);
        return;
      }
      if (url.pathname === "/oauth/authorize" && req.method === "GET") {
        handleAuthorize(req, res);
        return;
      }
      if (url.pathname === "/oauth/callback" && req.method === "GET") {
        handleCallback(req, res);
        return;
      }
      if (url.pathname === "/oauth/token" && req.method === "POST") {
        await handleToken(req, res);
        return;
      }

      // ── Authenticated MCP endpoints ────────────────────────────────
      if (!(await checkAuth(req, res))) return;

      if (url.pathname === "/mcp" && req.method === "POST") {
        const sessionId = req.headers["mcp-session-id"] as string | undefined;
        let transport: StreamableHTTPServerTransport;

        if (sessionId && transports.has(sessionId)) {
          transport = transports.get(sessionId)!;
        } else if (!sessionId) {
          transport = new StreamableHTTPServerTransport({
            sessionIdGenerator: () => randomUUID(),
            onsessioninitialized: (id) => {
              transports.set(id, transport);
            },
          });
          transport.onclose = () => {
            const id = [...transports.entries()].find(([, t]) => t === transport)?.[0];
            if (id) transports.delete(id);
          };
          await createMcpServer().connect(transport);
        } else {
          res.writeHead(400, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ error: "Invalid session" }));
          return;
        }

        await transport.handleRequest(req, res);
        return;
      }

      if (url.pathname === "/mcp" && req.method === "GET") {
        const sessionId = req.headers["mcp-session-id"] as string | undefined;
        if (sessionId && transports.has(sessionId)) {
          const transport = transports.get(sessionId)!;
          await transport.handleRequest(req, res);
          return;
        }
        res.writeHead(400, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ error: "Invalid or missing session" }));
        return;
      }

      if (url.pathname === "/mcp" && req.method === "DELETE") {
        const sessionId = req.headers["mcp-session-id"] as string | undefined;
        if (sessionId && transports.has(sessionId)) {
          const transport = transports.get(sessionId)!;
          await transport.handleRequest(req, res);
          return;
        }
        res.writeHead(400, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ error: "Invalid or missing session" }));
        return;
      }

      res.writeHead(404, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ error: "Not found" }));
    });

    httpServer.listen(httpPort, () => {
      console.error(`Search MCP server (HTTP) listening on port ${httpPort}`);
    });
  } else {
    const transport = new StdioServerTransport();
    await createMcpServer().connect(transport);
    console.error("Search MCP server started on stdio");
  }
}

main().catch((e) => {
  console.error("Failed to start MCP server:", e);
  process.exit(1);
});
