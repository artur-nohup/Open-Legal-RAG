import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import type { StreamableHTTPServerTransport } from "@modelcontextprotocol/sdk/server/streamableHttp.js";
import { ApiClient } from "./api-client.js";
import { exploreDataSchema, exploreDataDescription, exploreData } from "./tools/explore-data.js";
import { describeSchemaSchema, describeSchemaDescription, describeSchema } from "./tools/describe-schema.js";
import { manageRulesSchema, manageRulesDescription, manageRules } from "./tools/manage-rules.js";
import { operatePipelineSchema, operatePipelineDescription, operatePipeline } from "./tools/operate-pipeline.js";
import { getGuideSchema, getGuideDescription, getGuide } from "./tools/get-guide.js";
import { manageKnowledgeSchema, manageKnowledgeDescription, manageKnowledge } from "./tools/manage-knowledge.js";
import { getStepSchemasSchema, getStepSchemasDescription, getStepSchemas } from "./tools/get-step-schemas.js";
import { pipeDataSchema, pipeDataDescription, pipeData } from "./tools/pipe-data.js";
import {
  manageSearchIndexSchema,
  manageSearchIndexDescription,
  manageSearchIndex,
} from "./tools/manage-search-index.js";
import {
  pipelineKillSwitchSchema,
  pipelineKillSwitchDescription,
  pipelineKillSwitch,
} from "./tools/pipeline-kill-switch.js";

const apiClient = new ApiClient();

const server = new McpServer({
  name: "pipeline-manager",
  version: "1.0.0",
});

// Register tools
server.tool("explore_data", exploreDataDescription, exploreDataSchema.shape, async (args) => {
  try {
    return await exploreData(apiClient, exploreDataSchema.parse(args));
  } catch (e) {
    return {
      content: [{ type: "text" as const, text: `Error: ${e instanceof Error ? e.message : String(e)}` }],
      isError: true,
    };
  }
});

server.tool("describe_schema", describeSchemaDescription, describeSchemaSchema.shape, async (args) => {
  try {
    return await describeSchema(apiClient, describeSchemaSchema.parse(args));
  } catch (e) {
    return {
      content: [{ type: "text" as const, text: `Error: ${e instanceof Error ? e.message : String(e)}` }],
      isError: true,
    };
  }
});

server.tool("manage_rules", manageRulesDescription, manageRulesSchema.shape, async (args) => {
  try {
    return await manageRules(apiClient, manageRulesSchema.parse(args));
  } catch (e) {
    return {
      content: [{ type: "text" as const, text: `Error: ${e instanceof Error ? e.message : String(e)}` }],
      isError: true,
    };
  }
});

server.tool("operate_pipeline", operatePipelineDescription, operatePipelineSchema.shape, async (args) => {
  try {
    return await operatePipeline(apiClient, operatePipelineSchema.parse(args));
  } catch (e) {
    return {
      content: [{ type: "text" as const, text: `Error: ${e instanceof Error ? e.message : String(e)}` }],
      isError: true,
    };
  }
});

server.tool("get_guide", getGuideDescription, getGuideSchema.shape, async (args) => {
  try {
    return await getGuide(getGuideSchema.parse(args));
  } catch (e) {
    return {
      content: [{ type: "text" as const, text: `Error: ${e instanceof Error ? e.message : String(e)}` }],
      isError: true,
    };
  }
});

server.tool("manage_knowledge", manageKnowledgeDescription, manageKnowledgeSchema.shape, async (args) => {
  try {
    return await manageKnowledge(apiClient, manageKnowledgeSchema.parse(args));
  } catch (e) {
    return {
      content: [{ type: "text" as const, text: `Error: ${e instanceof Error ? e.message : String(e)}` }],
      isError: true,
    };
  }
});

server.tool("get_step_schemas", getStepSchemasDescription, getStepSchemasSchema.shape, async (args) => {
  try {
    return await getStepSchemas(apiClient, getStepSchemasSchema.parse(args));
  } catch (e) {
    return {
      content: [{ type: "text" as const, text: `Error: ${e instanceof Error ? e.message : String(e)}` }],
      isError: true,
    };
  }
});

server.tool("pipe_data", pipeDataDescription, pipeDataSchema.shape, async (args) => {
  try {
    return await pipeData(apiClient, pipeDataSchema.parse(args));
  } catch (e) {
    return {
      content: [{ type: "text" as const, text: `Error: ${e instanceof Error ? e.message : String(e)}` }],
      isError: true,
    };
  }
});

server.tool("manage_search_index", manageSearchIndexDescription, manageSearchIndexSchema.shape, async (args) => {
  try {
    return await manageSearchIndex(apiClient, manageSearchIndexSchema.parse(args));
  } catch (e) {
    return {
      content: [{ type: "text" as const, text: `Error: ${e instanceof Error ? e.message : String(e)}` }],
      isError: true,
    };
  }
});

server.tool("pipeline_kill_switch", pipelineKillSwitchDescription, pipelineKillSwitchSchema.shape, async (args) => {
  try {
    return await pipelineKillSwitch(apiClient, pipelineKillSwitchSchema.parse(args));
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
    // HTTP transport using StreamableHTTPServerTransport
    const { StreamableHTTPServerTransport } = await import("@modelcontextprotocol/sdk/server/streamableHttp.js");
    const { createServer } = await import("node:http");
    const { randomUUID } = await import("node:crypto");

    const transports = new Map<string, StreamableHTTPServerTransport>();

    const httpServer = createServer(async (req, res) => {
      const url = new URL(req.url || "/", `http://localhost:${httpPort}`);

      if (url.pathname === "/mcp" && req.method === "POST") {
        // Check for existing session
        const sessionId = req.headers["mcp-session-id"] as string | undefined;
        let transport: StreamableHTTPServerTransport;

        if (sessionId && transports.has(sessionId)) {
          transport = transports.get(sessionId)!;
        } else if (!sessionId) {
          // New session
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

      // Health check
      if (url.pathname === "/health") {
        res.writeHead(200, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ status: "ok" }));
        return;
      }

      res.writeHead(404, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ error: "Not found" }));
    });

    httpServer.listen(httpPort, () => {
      console.error(`Pipeline MCP server (HTTP) listening on port ${httpPort}`);
    });
  } else {
    // stdio transport (default)
    const transport = new StdioServerTransport();
    await server.connect(transport);
    console.error("Pipeline MCP server started on stdio");
  }
}

main().catch((e) => {
  console.error("Failed to start MCP server:", e);
  process.exit(1);
});
