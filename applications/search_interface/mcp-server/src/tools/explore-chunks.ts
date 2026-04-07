import { z } from "zod";
import type { Client } from "@elastic/elasticsearch";
import {
  fetchDocumentChunks,
  buildTree,
  getContext,
  getTreeFlat,
  readChunk,
  getBreadcrumb,
} from "../chunk-utils.js";

const DEFAULT_INDEX = process.env.ES_INDEX_NAME || "nda_documents_hq_d1536";

export const exploreChunksDescription =
  "Navigate a document's chunk hierarchy from search results. Use 'tree' for an overview, 'context' for parent/siblings/children, 'read' for full content with surrounding context, or 'breadcrumb' for the heading trail.";

export const exploreChunksSchema = z.object({
  action: z
    .enum(["context", "tree", "read", "breadcrumb"])
    .describe("'context' = parent/siblings/children. 'tree' = full structure. 'read' = full content. 'breadcrumb' = heading trail."),
  doc_id: z.string().describe("row_key (document ID) from search results"),
  chunk_path: z.string().optional().describe("hierarchy_path of the target chunk (defaults to document root)"),
  index: z.string().optional().describe(`Elasticsearch index (defaults to ${DEFAULT_INDEX})`),
});

type Args = z.infer<typeof exploreChunksSchema>;

export async function exploreChunks(client: Client, args: Args) {
  const index = args.index || DEFAULT_INDEX;
  const chunks = await fetchDocumentChunks(client, args.doc_id, index);

  if (chunks.length === 0) {
    return {
      content: [
        {
          type: "text" as const,
          text: `No chunks found for document '${args.doc_id}' in index '${index}'`,
        },
      ],
      isError: true,
    };
  }

  const tree = buildTree(chunks);
  const targetPath = args.chunk_path || "__document__";

  switch (args.action) {
    case "context": {
      const result = getContext(tree, targetPath);
      if (!result) {
        return {
          content: [{ type: "text" as const, text: `Chunk path '${targetPath}' not found in document '${args.doc_id}'` }],
          isError: true,
        };
      }
      return {
        content: [{ type: "text" as const, text: JSON.stringify(result, null, 2) }],
      };
    }

    case "tree": {
      const entries = getTreeFlat(tree);
      return {
        content: [
          {
            type: "text" as const,
            text: JSON.stringify({ doc_id: args.doc_id, total_chunks: chunks.length, tree: entries }, null, 2),
          },
        ],
      };
    }

    case "read": {
      const result = readChunk(tree, targetPath, chunks);
      if (!result) {
        return {
          content: [{ type: "text" as const, text: `Chunk path '${targetPath}' not found in document '${args.doc_id}'` }],
          isError: true,
        };
      }
      return {
        content: [{ type: "text" as const, text: JSON.stringify(result, null, 2) }],
      };
    }

    case "breadcrumb": {
      const trail = getBreadcrumb(tree, targetPath);
      if (!trail) {
        return {
          content: [{ type: "text" as const, text: `Chunk path '${targetPath}' not found in document '${args.doc_id}'` }],
          isError: true,
        };
      }
      return {
        content: [{ type: "text" as const, text: JSON.stringify({ doc_id: args.doc_id, breadcrumb: trail }, null, 2) }],
      };
    }
  }
}
