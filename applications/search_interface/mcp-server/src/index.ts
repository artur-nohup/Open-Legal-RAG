import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import type { StreamableHTTPServerTransport } from "@modelcontextprotocol/sdk/server/streamableHttp.js";
import { getEsClient } from "./es-client.js";
import { discoverIndexSchema, discoverIndexDescription, discoverIndex } from "./tools/discover-index.js";
import { searchSchema, searchDescription, search } from "./tools/search.js";
import { exploreChunksSchema, exploreChunksDescription, exploreChunks } from "./tools/explore-chunks.js";

const server = new McpServer({
  name: "search-interface",
  version: "1.0.0",
});

// ES client is created lazily on first tool call (so server starts without credentials)
function es() {
  return getEsClient();
}

// Register tools
server.tool("discover_index", discoverIndexDescription, discoverIndexSchema.shape, async (args) => {
  try {
    return await discoverIndex(es(), discoverIndexSchema.parse(args));
  } catch (e) {
    return {
      content: [{ type: "text" as const, text: `Error: ${e instanceof Error ? e.message : String(e)}` }],
      isError: true,
    };
  }
});

server.tool("search", searchDescription, searchSchema.shape, async (args) => {
  try {
    return await search(es(), searchSchema.parse(args));
  } catch (e) {
    return {
      content: [{ type: "text" as const, text: `Error: ${e instanceof Error ? e.message : String(e)}` }],
      isError: true,
    };
  }
});

server.tool("explore_chunks", exploreChunksDescription, exploreChunksSchema.shape, async (args) => {
  try {
    return await exploreChunks(es(), exploreChunksSchema.parse(args));
  } catch (e) {
    return {
      content: [{ type: "text" as const, text: `Error: ${e instanceof Error ? e.message : String(e)}` }],
      isError: true,
    };
  }
});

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
          await server.connect(transport);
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

      if (url.pathname === "/health") {
        res.writeHead(200, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ status: "ok" }));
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
    await server.connect(transport);
    console.error("Search MCP server started on stdio");
  }
}

main().catch((e) => {
  console.error("Failed to start MCP server:", e);
  process.exit(1);
});
