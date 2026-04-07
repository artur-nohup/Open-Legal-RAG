"use client";

import { useMemo, useState } from "react";
import { useTheme } from "next-themes";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type { Chunk } from "@/lib/types";
import {
  buildAnnotation,
  DEPTH_COLORS,
  CHUNK_TYPE_COLORS,
  CHUNK_TYPE_DESCRIPTIONS,
  DEFAULT_CHUNK_TYPE_COLOR,
  type AnnotatedLine,
  type BarSlot,
} from "@/lib/chunk-annotation";
import { getChunkDepth } from "@/lib/chunk-hierarchy";

interface ChunkVisualizationProps {
  chunks: Chunk[];
  extractedText: string | null;
}

export function ChunkVisualization({
  chunks,
  extractedText,
}: ChunkVisualizationProps) {
  const { resolvedTheme } = useTheme();
  const isDark = resolvedTheme === "dark";

  const annotation = useMemo(() => {
    if (!extractedText) return null;
    return buildAnnotation(chunks, extractedText, isDark);
  }, [chunks, extractedText, isDark]);

  if (!annotation) {
    return <ChunkTable chunks={chunks} />;
  }

  return (
    <div className="flex h-full flex-col">
      <Legends
        maxDepth={annotation.maxDepth}
        chunkTypesUsed={annotation.chunkTypesUsed}
      />
      <ScrollArea className="flex-1 min-h-0">
        <div className="font-mono text-xs leading-[1.55] overflow-hidden">

          {annotation.lines.map((line) => (
          <LineRow
            key={line.number}
            line={line}
            maxDepth={annotation.maxDepth}
          />
        ))}
        </div>
      </ScrollArea>
    </div>
  );
}

// ── Legends ─────────────────────────────────────────────────────────────────

function Legends({
  maxDepth,
  chunkTypesUsed,
}: {
  maxDepth: number;
  chunkTypesUsed: string[];
}) {
  const [open, setOpen] = useState(true);

  return (
    <div className="border-b">
      <button
        onClick={() => setOpen(!open)}
        className="w-full px-3 py-1.5 text-left text-[10px] font-medium text-muted-foreground hover:bg-muted/50 flex items-center gap-1"
      >
        <span className={`transition-transform ${open ? "rotate-90" : ""}`}>
          ▶
        </span>
        Legend
      </button>
      {open && (
        <div className="px-3 pb-2 space-y-2">
          {/* Depth legend */}
          <div className="flex flex-wrap items-center gap-3">
            <span className="text-[10px] font-medium text-muted-foreground">
              Depth:
            </span>
            {Array.from({ length: maxDepth + 1 }, (_, d) => (
              <span key={d} className="flex items-center gap-1">
                <span
                  className="inline-block w-2.5 h-4 rounded-sm"
                  style={{
                    background: DEPTH_COLORS[d % DEPTH_COLORS.length],
                    opacity: 0.55,
                  }}
                />
                <span className="text-[10px]">{d}</span>
              </span>
            ))}
          </div>

          {/* Chunk type legend */}
          {chunkTypesUsed.length > 0 && (
            <div className="flex flex-wrap items-center gap-3">
              <span className="text-[10px] font-medium text-muted-foreground">
                Types:
              </span>
              {chunkTypesUsed.map((ct) => (
                <span key={ct} className="flex items-center gap-1">
                  <span
                    className="inline-block w-3 h-3 rounded-sm"
                    style={{
                      background:
                        CHUNK_TYPE_COLORS[ct] ?? DEFAULT_CHUNK_TYPE_COLOR,
                    }}
                  />
                  <span className="text-[10px] font-semibold">{ct}</span>
                  {CHUNK_TYPE_DESCRIPTIONS[ct] && (
                    <span className="text-[10px] text-muted-foreground">
                      {CHUNK_TYPE_DESCRIPTIONS[ct]}
                    </span>
                  )}
                </span>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

// ── Line row ────────────────────────────────────────────────────────────────

function LineRow({
  line,
  maxDepth,
}: {
  line: AnnotatedLine;
  maxDepth: number;
}) {
  const boundaryClass =
    line.boundaryType === "major"
      ? "border-t-2 border-muted-foreground/40 mt-2 pt-1"
      : line.boundaryType === "minor"
        ? "border-t border-muted-foreground/20 mt-1 pt-0.5"
        : "";

  // Build stacked background CSS
  const bgStyle =
    line.bgLayers.length > 0
      ? line.bgLayers
          .map((bg) => `linear-gradient(${bg},${bg})`)
          .join(", ")
      : undefined;

  return (
    <div className="flex min-h-[1.55em] items-stretch">
      {/* Line number */}
      <span className="w-10 flex-shrink-0 text-right pr-2 text-muted-foreground/60 select-none">
        {line.number}
      </span>

      {/* Depth bar gutter */}
      <span className="flex flex-shrink-0 gap-0.5 mr-1.5">
        {line.bars.map((bar, d) => (
          <DepthBar key={d} bar={bar} />
        ))}
        {/* Fill empty slots if bars array is shorter than maxDepth+1 */}
        {line.bars.length < maxDepth + 1 &&
          Array.from({ length: maxDepth + 1 - line.bars.length }, (_, i) => (
            <span key={`empty-${i}`} className="w-2 flex-shrink-0" />
          ))}
      </span>

      {/* Text area */}
      <span
        className={`flex-1 min-w-0 whitespace-pre-wrap break-words px-1 rounded-sm ${boundaryClass}`}
        style={bgStyle ? { background: bgStyle } : undefined}
      >
        {line.chunkType && line.boundaryType && (
          <span
            className="inline-block px-1 mr-1 text-[9px] font-semibold text-white rounded-sm align-middle"
            style={{
              background:
                CHUNK_TYPE_COLORS[line.chunkType] ?? DEFAULT_CHUNK_TYPE_COLOR,
            }}
          >
            {line.chunkType}
          </span>
        )}
        {line.text}
      </span>
    </div>
  );
}

// ── Depth bar ───────────────────────────────────────────────────────────────

function DepthBar({ bar }: { bar: BarSlot | null }) {
  if (!bar) {
    return <span className="w-2 flex-shrink-0" />;
  }

  const color = DEPTH_COLORS[bar.depth % DEPTH_COLORS.length];
  const tooltip = `Depth ${bar.depth}: ${bar.hierarchyPath || `Chunk ${bar.chunkIndex + 1}`}`;

  let className = "w-2 flex-shrink-0";
  if (bar.pos === "first")
    className += " mt-1.5 rounded-t-sm";
  else if (bar.pos === "last")
    className += " mb-1.5 rounded-b-sm";
  else if (bar.pos === "only")
    className += " mt-1.5 mb-1.5 rounded-sm";

  return (
    <span
      className={className}
      style={{ background: color }}
      title={tooltip}
    />
  );
}

// ── Fallback chunk table ────────────────────────────────────────────────────

function ChunkTable({ chunks }: { chunks: Chunk[] }) {
  // Flatten for table display
  const flat: Chunk[] = [];
  function flatten(list: Chunk[]) {
    for (const c of list) {
      flat.push(c);
      if (c.children?.length) flatten(c.children);
    }
  }
  flatten(chunks);

  return (
    <ScrollArea className="h-full">
      <div className="p-3">
        <p className="text-xs text-muted-foreground mb-2">
          Extracted text not available — showing chunk table.
        </p>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead className="text-[10px] h-6">#</TableHead>
              <TableHead className="text-[10px] h-6">Lines</TableHead>
              <TableHead className="text-[10px] h-6">Depth</TableHead>
              <TableHead className="text-[10px] h-6">Type</TableHead>
              <TableHead className="text-[10px] h-6">Path</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {flat.map((c, i) => (
              <TableRow key={i}>
                <TableCell className="text-[10px] py-1">{i + 1}</TableCell>
                <TableCell className="text-[10px] py-1 tabular-nums">
                  {c.start_line}–{c.end_line}
                </TableCell>
                <TableCell className="text-[10px] py-1">
                  {getChunkDepth(c)}
                </TableCell>
                <TableCell className="text-[10px] py-1">
                  {c.chunk_type ? (
                    <Badge
                      variant="secondary"
                      className="text-[9px] px-1 py-0"
                      style={{
                        background:
                          CHUNK_TYPE_COLORS[c.chunk_type] ??
                          DEFAULT_CHUNK_TYPE_COLOR,
                        color: "white",
                      }}
                    >
                      {c.chunk_type}
                    </Badge>
                  ) : (
                    <span className="text-muted-foreground">—</span>
                  )}
                </TableCell>
                <TableCell className="text-[10px] py-1 font-mono">
                  {c.hierarchy_path}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </ScrollArea>
  );
}
