import type { Chunk } from "./types";
import { getChunkDepth } from "./chunk-hierarchy";

// ── Depth-based colors (10 levels) ──────────────────────────────────────────

export const DEPTH_COLORS = [
  "#2563eb", // 0 – blue
  "#16a34a", // 1 – green
  "#ea580c", // 2 – orange
  "#9333ea", // 3 – purple
  "#dc2626", // 4 – red
  "#0891b2", // 5 – cyan
  "#db2777", // 6 – pink
  "#ca8a04", // 7 – yellow
  "#4f46e5", // 8 – indigo
  "#059669", // 9 – emerald
];

// Light-theme RGBA tint layers (stacked cumulatively per depth)
export const DEPTH_BG_LIGHT = [
  "rgba(37,99,235,0.06)",
  "rgba(22,163,74,0.06)",
  "rgba(234,88,12,0.06)",
  "rgba(147,51,234,0.06)",
  "rgba(220,38,38,0.06)",
  "rgba(8,145,178,0.06)",
  "rgba(219,39,119,0.06)",
  "rgba(202,138,4,0.06)",
  "rgba(79,70,229,0.06)",
  "rgba(5,150,105,0.06)",
];

// Dark-theme RGBA tint layers (slightly stronger so they read on dark bg)
export const DEPTH_BG_DARK = [
  "rgba(96,165,250,0.10)",
  "rgba(74,222,128,0.10)",
  "rgba(251,146,60,0.10)",
  "rgba(192,132,252,0.10)",
  "rgba(248,113,113,0.10)",
  "rgba(34,211,238,0.10)",
  "rgba(244,114,182,0.10)",
  "rgba(250,204,21,0.10)",
  "rgba(129,140,248,0.10)",
  "rgba(52,211,153,0.10)",
];

// ── Chunk type colors ───────────────────────────────────────────────────────

export const CHUNK_TYPE_COLORS: Record<string, string> = {
  HEADER: "#3b82f6",
  TABLE_OF_CONTENT: "#0ea5e9",
  HEADING: "#a855f7",
  FOOTER: "#6b7280",
  CLAUSE: "#10b981",
  PREAMBLE: "#8b5cf6",
  DEFINITIONS: "#06b6d4",
  BODY: "#22c55e",
  SIGNATURE: "#f97316",
  SCHEDULE: "#ec4899",
  BOILERPLATE: "#a3a3a3",
};

export const DEFAULT_CHUNK_TYPE_COLOR = "#9ca3af";

export const CHUNK_TYPE_DESCRIPTIONS: Record<string, string> = {
  HEADER: "Document front matter: title page, letterhead, parties",
  TABLE_OF_CONTENT: "Table of contents / navigational listings",
  HEADING: "Section or subsection title within the body",
  FOOTER: "End matter: signature blocks, IN WITNESS WHEREOF",
  CLAUSE: "A distinct legal provision or obligation",
  PREAMBLE: "Introductory text before main body",
  DEFINITIONS: "Defined terms section",
  BODY: "Main body text",
  SIGNATURE: "Signature blocks and fields",
  SCHEDULE: "Schedules or appendices",
  BOILERPLATE: "Standard boilerplate clauses",
};

// ── Types ───────────────────────────────────────────────────────────────────

export type BarPosition = "first" | "last" | "mid" | "only";

export interface BarSlot {
  pos: BarPosition;
  depth: number;
  chunkIndex: number;
  hierarchyPath: string;
  chunkType: string | null;
}

export interface AnnotatedLine {
  number: number;
  text: string;
  bars: (BarSlot | null)[];
  bgLayers: string[];
  boundaryType: "major" | "minor" | null;
  chunkType: string | null;
}

export interface TopLevelChunk {
  index: number;
  label: string;
  startLine: number;
  endLine: number;
  chunkType: string | null;
}

export interface AnnotationResult {
  lines: AnnotatedLine[];
  maxDepth: number;
  topLevelChunks: TopLevelChunk[];
  chunkTypesUsed: string[];
}

// ── Build annotation ────────────────────────────────────────────────────────

export function buildAnnotation(
  chunks: Chunk[],
  extractedText: string,
  isDark: boolean,
): AnnotationResult {
  // 1. Flatten the chunk tree
  const flatChunks: Chunk[] = [];
  function flatten(list: Chunk[]) {
    for (const chunk of list) {
      flatChunks.push(chunk);
      if (chunk.children?.length) flatten(chunk.children);
    }
  }
  flatten(chunks);

  // 2. Build line_layers: for each line, all chunks that cover it
  const lineLayers = new Map<number, { chunkIndex: number; depth: number; hierarchyPath: string; chunkType: string | null }[]>();
  let maxDepth = 0;
  const chunkTypesUsed = new Set<string>();

  for (let i = 0; i < flatChunks.length; i++) {
    const chunk = flatChunks[i];
    const startLine = chunk.start_line ?? 0;
    const endLine = chunk.end_line ?? 0;
    const depth = getChunkDepth(chunk);
    if (depth > maxDepth) maxDepth = depth;
    if (chunk.chunk_type) chunkTypesUsed.add(chunk.chunk_type);

    for (let lineNum = startLine; lineNum <= endLine; lineNum++) {
      if (!lineLayers.has(lineNum)) lineLayers.set(lineNum, []);
      lineLayers.get(lineNum)!.push({
        chunkIndex: i,
        depth,
        hierarchyPath: chunk.hierarchy_path ?? "",
        chunkType: chunk.chunk_type ?? null,
      });
    }
  }

  // Sort by depth and deduplicate
  for (const [, layers] of lineLayers) {
    layers.sort((a, b) => a.depth - b.depth);
    const seen = new Set<number>();
    const unique: typeof layers = [];
    for (const l of layers) {
      if (!seen.has(l.depth)) {
        seen.add(l.depth);
        unique.push(l);
      }
    }
    layers.length = 0;
    layers.push(...unique);
  }

  // 3. Build chunk_ranges for boundary detection
  const chunkRanges = new Map<string, [number, number]>();
  for (let i = 0; i < flatChunks.length; i++) {
    const c = flatChunks[i];
    chunkRanges.set(
      `${getChunkDepth(c)}:${i}`,
      [c.start_line ?? 0, c.end_line ?? 0]
    );
  }

  // 4. Split text into lines and annotate
  const textLines = extractedText.split("\n");
  const bgPalette = isDark ? DEPTH_BG_DARK : DEPTH_BG_LIGHT;
  const annotatedLines: AnnotatedLine[] = [];

  for (let idx = 0; idx < textLines.length; idx++) {
    const lineNumber = idx + 1;
    const layers = lineLayers.get(lineNumber) ?? [];

    // Depth bar info per slot
    const bars: (BarSlot | null)[] = [];
    for (let d = 0; d <= maxDepth; d++) {
      const layer = layers.find((l) => l.depth === d);
      if (!layer) {
        bars.push(null);
        continue;
      }
      const range = chunkRanges.get(`${d}:${layer.chunkIndex}`);
      const [start, end] = range ?? [lineNumber, lineNumber];
      let pos: BarPosition;
      if (start === end) pos = "only";
      else if (lineNumber === start) pos = "first";
      else if (lineNumber === end) pos = "last";
      else pos = "mid";

      bars.push({
        pos,
        depth: d,
        chunkIndex: layer.chunkIndex,
        hierarchyPath: layer.hierarchyPath,
        chunkType: layer.chunkType,
      });
    }

    // Cumulative background shading
    const activeDepths = [...new Set(layers.map((l) => l.depth))].sort((a, b) => a - b);
    const bgLayers = activeDepths.map((d) => bgPalette[d % bgPalette.length]);

    // Boundary type
    const startsAtDepth = bars
      .filter((b): b is BarSlot => b !== null && (b.pos === "first" || b.pos === "only"))
      .map((b) => b.depth);
    let boundaryType: "major" | "minor" | null = null;
    if (startsAtDepth.includes(0)) boundaryType = "major";
    else if (startsAtDepth.length > 0) boundaryType = "minor";

    // Chunk type from deepest active chunk
    let chunkType: string | null = null;
    for (let i = layers.length - 1; i >= 0; i--) {
      if (layers[i].chunkType) {
        chunkType = layers[i].chunkType;
        break;
      }
    }

    annotatedLines.push({
      number: lineNumber,
      text: textLines[idx],
      bars,
      bgLayers,
      boundaryType,
      chunkType,
    });
  }

  // 5. Top-level chunks (depth 0) for legend
  const topLevelChunks: TopLevelChunk[] = [];
  for (let i = 0; i < flatChunks.length; i++) {
    const chunk = flatChunks[i];
    if (getChunkDepth(chunk) !== 0) continue;
    const hp = chunk.hierarchy_path ?? "";
    const content = chunk.content ?? "";
    let label: string;
    if (hp) {
      label = hp;
    } else if (content) {
      const firstLine = content.split("\n")[0];
      label = firstLine.length > 40 ? firstLine.slice(0, 40) + "..." : firstLine;
    } else {
      label = `Chunk ${i + 1}`;
    }
    topLevelChunks.push({
      index: i,
      label,
      startLine: chunk.start_line ?? 0,
      endLine: chunk.end_line ?? 0,
      chunkType: chunk.chunk_type ?? null,
    });
  }

  return {
    lines: annotatedLines,
    maxDepth,
    topLevelChunks,
    chunkTypesUsed: [...chunkTypesUsed].sort(),
  };
}
