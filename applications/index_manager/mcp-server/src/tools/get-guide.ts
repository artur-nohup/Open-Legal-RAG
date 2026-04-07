import { z } from "zod";
import type { CallToolResult } from "@modelcontextprotocol/sdk/types.js";
import { readFile } from "node:fs/promises";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { getAccessLevel, ACCESS_MATRIX } from "../access.js";

const __dirname = dirname(fileURLToPath(import.meta.url));
const GUIDE_PATH = resolve(__dirname, "../../../documentation/agent-rule-builder-guide.md");

let cached: string | null = null;
const preprocessSectionValue = (value: unknown): unknown => {
  if (typeof value !== "string") {
    return value;
  }

  const trimmed = value.trim();
  return /^\d+$/.test(trimmed) ? parseInt(trimmed, 10) : value;
};

const normalizeSectionInput = (value: GetGuideInput["section"]): GetGuideInput["section"] => {
  if (typeof value !== "string") {
    return value;
  }

  const trimmed = value.trim();
  return /^\d+$/.test(trimmed) ? parseInt(trimmed, 10) : value;
};

export const getGuideSchema = z.object({
  section: z.preprocess(preprocessSectionValue, z.union([
    z.number().int().min(1).max(15),
    z.string(),
  ])).optional()
    .describe("Optional: section number (1-15) or keyword to match section title. Omit for the full guide."),
});

export type GetGuideInput = z.infer<typeof getGuideSchema>;

export const getGuideDescription =
  "Fetch the pipeline rule-building guide. Call with no args for the full guide (recommended on first use). " +
  "Use 'section' param to fetch a specific section by number (1-15) or keyword (e.g. 'match_sql', 'step_config', " +
  "'workflow', 'pipe_data', 'knowledge'). Returns system overview, pipeline DAG, SELECT rule guidance, " +
  "step schema guidance, shell-based selective editing guidance, CRUD patterns, sync/validate/rerun workflows, " +
  "agent knowledge guidance, and your current access level.";

export async function getGuide(args: GetGuideInput): Promise<CallToolResult> {
  const level = getAccessLevel();

  if (!cached) {
    cached = await readFile(GUIDE_PATH, "utf-8");
  }

  const sections = parseSections(cached);
  const section = normalizeSectionInput(args.section);

  // No section filter — return full guide
  if (section === undefined) {
    const accessSection = buildAccessSection(level);
    const text = `> **Access level: \`${level}\`**\n\n${cached}\n\n---\n\n${accessSection}`;
    return { content: [{ type: "text", text }] };
  }

  // Section filter — find and return matching section(s)
  const toc = sections.map((s) => `${s.num}. ${s.title}`).join("\n");

  if (typeof section === "number") {
    const match = sections.find((s) => s.num === section);
    if (!match) {
      return {
        content: [{ type: "text", text: `No section ${section}. Available sections:\n${toc}` }],
        isError: true,
      };
    }
    return {
      content: [{ type: "text", text: `> **Access level: \`${level}\`** | Showing section ${match.num}\n\n${match.content}\n\n---\n**All sections:**\n${toc}` }],
    };
  }

  // String keyword — case-insensitive partial match on title
  const keyword = section.toLowerCase();
  const matches = sections.filter((s) => s.title.toLowerCase().includes(keyword));

  if (matches.length === 0) {
    return {
      content: [{ type: "text", text: `No section matching "${section}". Available sections:\n${toc}` }],
      isError: true,
    };
  }

  if (matches.length === 1) {
    return {
      content: [{ type: "text", text: `> **Access level: \`${level}\`** | Showing section ${matches[0].num}\n\n${matches[0].content}\n\n---\n**All sections:**\n${toc}` }],
    };
  }

  // Multiple matches — return all
  const combined = matches.map((s) => s.content).join("\n\n---\n\n");
  return {
    content: [{ type: "text", text: `> **Access level: \`${level}\`** | Showing ${matches.length} matching sections\n\n${combined}\n\n---\n**All sections:**\n${toc}` }],
  };
}

interface Section {
  num: number;
  title: string;
  content: string;
}

function parseSections(guide: string): Section[] {
  const sections: Section[] = [];
  // Split on "## N." headings (the guide uses "## 1. Title" format)
  const parts = guide.split(/\n(?=## \d+\.)/);

  for (const part of parts) {
    const match = part.match(/^## (\d+)\.\s+(.+)/);
    if (match) {
      sections.push({
        num: parseInt(match[1], 10),
        title: match[2].trim(),
        content: part.trim(),
      });
    }
  }
  return sections;
}

function buildAccessSection(currentLevel: string): string {
  const lines = [
    "## Access Levels",
    "",
    `**Your current level: \`${currentLevel}\`**`,
    "",
    "| Level | Description |",
    "|-------|-------------|",
    "| `viewer` | Read-only. Explore data, read rules, fetch guide, inspect step schemas, and run read-only piping. |",
    "| `operator` | Also: preview, sync, rerun, wake. |",
    "| `admin` | Full access. Also: create, update, patch, delete, rollback rules and write back edits. |",
    "",
    "| Tool | Action | Min Level |",
    "|------|--------|-----------|",
  ];

  const toolOrder = [
    "explore_data",
    "describe_schema",
    "get_guide",
    "get_step_schemas",
    "manage_rules",
    "operate_pipeline",
    "pipe_data",
    "manage_knowledge",
  ];
  for (const tool of toolOrder) {
    const actions = ACCESS_MATRIX[tool];
    if (!actions) {
      lines.push(`| \`${tool}\` | *all* | viewer |`);
    } else {
      for (const [action, level] of Object.entries(actions)) {
        lines.push(`| \`${tool}\` | \`${action}\` | ${level} |`);
      }
    }
  }

  return lines.join("\n");
}
