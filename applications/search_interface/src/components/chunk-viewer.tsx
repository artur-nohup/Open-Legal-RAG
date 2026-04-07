"use client";

import { useState } from "react";
import {
  ArrowUp,
  ArrowDown,
  ChevronUp,
  ChevronDown,
  Copy,
  Check,
  Download,
  ChevronRight,
  Layers,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { DOCUMENT_ROOT_PATH } from "@/lib/chunk-utils";
import { ChunkNavigation } from "@/lib/types";

interface ChunkViewerProps {
  navigation: ChunkNavigation;
  onNavigate: (hierarchyPath: string) => void;
  onDownloadOriginalDocument: () => void;
}

export function ChunkViewer({
  navigation,
  onNavigate,
  onDownloadOriginalDocument,
}: ChunkViewerProps) {
  const [copied, setCopied] = useState(false);

  const { current, parent, previousSibling, nextSibling, breadcrumb } =
    navigation;
  const hasLineRange =
    current.start_line > 0 && current.end_line >= current.start_line;
  const hasCopyableContent = current.content.trim().length > 0;
  const isSyntheticWithoutText =
    Boolean(current.is_synthetic) && !hasCopyableContent;

  const handleCopy = async () => {
    if (!hasCopyableContent) return;
    await navigator.clipboard.writeText(current.content);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const depthLabel = (depth: number) => {
    if (depth < 0) return "Full document";
    const labels = ["Section", "Sub-clause", "Sub-sub-clause", "Item"];
    return labels[depth] || `Depth ${depth}`;
  };

  const pathLabel = (path: string) =>
    path === DOCUMENT_ROOT_PATH ? "Document" : path;
  const firstChild = current.children[0] ?? null;
  const contentPanel = isSyntheticWithoutText ? (
    <p
      className="text-sm leading-relaxed text-muted-foreground whitespace-pre-wrap break-words"
      style={{ overflowWrap: "anywhere" }}
    >
      This hierarchy node is reconstructed from indexed structure only.
      No stored chunk text is available for it.
    </p>
  ) : (() => {
    const headingLineCount = current.heading_line_count ?? 0;
    if (headingLineCount > 0) {
      const lines = current.content.split("\n");
      const heading = lines.slice(0, headingLineCount).join("\n").trim();
      const body = lines.slice(headingLineCount).join("\n").trim();
      return (
        <>
          <p
            className="text-sm leading-relaxed whitespace-pre-wrap break-words font-semibold bg-muted/60 rounded px-2 py-1 mb-2"
            style={{ overflowWrap: "anywhere" }}
          >
            {heading}
          </p>
          {body && (
            <p
              className="text-sm leading-relaxed whitespace-pre-wrap break-words"
              style={{ overflowWrap: "anywhere" }}
            >
              {body}
            </p>
          )}
        </>
      );
    }
    return (
      <p
        className="text-sm leading-relaxed whitespace-pre-wrap break-words"
        style={{ overflowWrap: "anywhere" }}
      >
        {current.content.trim()}
      </p>
    );
  })();

  return (
    <div className="h-full w-full flex flex-col rounded-lg border bg-card" style={{ minWidth: 0 }}>
      {/* Header area */}
      <div className="p-3 space-y-2 shrink-0 overflow-hidden">
        {/* Row 1: breadcrumb + copy */}
        <div className="flex items-center gap-1.5 min-w-0">
          <Layers className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
          <div className="flex items-center gap-1 text-sm flex-wrap min-w-0 flex-1">
            {breadcrumb.map((node, i) => (
              <span key={node.hierarchy_path} className="flex items-center gap-1">
                {i > 0 && (
                  <ChevronRight className="h-3 w-3 text-muted-foreground shrink-0" />
                )}
                <button
                  onClick={() => onNavigate(node.hierarchy_path)}
                  className={`hover:text-primary transition-colors whitespace-nowrap ${
                    node.hierarchy_path === current.hierarchy_path
                      ? "text-primary font-semibold"
                      : "text-muted-foreground hover:underline"
                  }`}
                >
                  {pathLabel(node.hierarchy_path)}
                </button>
              </span>
            ))}
          </div>
          <div className="flex items-center gap-1 shrink-0">
            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  variant="ghost"
                  size="icon"
                  className="h-7 w-7"
                  onClick={onDownloadOriginalDocument}
                >
                  <Download className="h-3.5 w-3.5" />
                </Button>
              </TooltipTrigger>
              <TooltipContent>Download text export</TooltipContent>
            </Tooltip>
            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  variant="ghost"
                  size="icon"
                  className="h-7 w-7"
                  disabled={!hasCopyableContent}
                  onClick={handleCopy}
                >
                  {copied ? (
                    <Check className="h-3.5 w-3.5 text-green-600" />
                  ) : (
                    <Copy className="h-3.5 w-3.5" />
                  )}
                </Button>
              </TooltipTrigger>
              <TooltipContent>{copied ? "Copied!" : "Copy text"}</TooltipContent>
            </Tooltip>
          </div>
        </div>

        {/* Row 2: doc title */}
        <p className="text-xs text-muted-foreground truncate">
          {navigation.documentTitle}
        </p>

        {/* Row 3: badges + nav buttons combined */}
        <div className="flex items-center gap-1.5 flex-wrap">
          {current.chunk_type && (
            <Badge variant="secondary" className="bg-primary/10 text-primary text-xs">
              {current.chunk_type}
            </Badge>
          )}
          <Badge variant="outline" className="font-mono text-xs">
            {pathLabel(current.hierarchy_path)}
          </Badge>
          <Badge variant="outline" className="text-xs">
            {depthLabel(current.depth)}
          </Badge>
          {hasLineRange && (
            <Badge variant="outline" className="text-xs">
              L{current.start_line}&ndash;{current.end_line}
            </Badge>
          )}
          {current.is_synthetic && (
            <Badge variant="outline" className="text-xs">
              Synthetic
            </Badge>
          )}
          {current.content_source === "reconstructed" && (
            <Badge variant="outline" className="text-xs">
              Reconstructed text
            </Badge>
          )}

          <div className="flex items-center gap-1 ml-auto shrink-0">
            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  variant="outline"
                  size="icon"
                  className="h-7 w-7"
                  disabled={!parent}
                  onClick={() => parent && onNavigate(parent.hierarchy_path)}
                >
                  <ChevronUp className="h-3.5 w-3.5" />
                </Button>
              </TooltipTrigger>
              <TooltipContent>
                {parent ? `Parent: ${pathLabel(parent.hierarchy_path)}` : "At document root"}
              </TooltipContent>
            </Tooltip>

            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  variant="outline"
                  size="icon"
                  className="h-7 w-7"
                  disabled={!firstChild}
                  onClick={() => firstChild && onNavigate(firstChild.hierarchy_path)}
                >
                  <ChevronDown className="h-3.5 w-3.5" />
                </Button>
              </TooltipTrigger>
              <TooltipContent>
                {firstChild
                  ? `Zoom in (${current.children.length} children)`
                  : "No child chunks"}
              </TooltipContent>
            </Tooltip>

            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  variant="outline"
                  size="icon"
                  className="h-7 w-7"
                  disabled={!previousSibling}
                  onClick={() =>
                    previousSibling &&
                    onNavigate(previousSibling.hierarchy_path)
                  }
                >
                  <ArrowUp className="h-3.5 w-3.5" />
                </Button>
              </TooltipTrigger>
              <TooltipContent>
                {previousSibling
                  ? `Prev: ${previousSibling.hierarchy_path}`
                  : "No previous"}
              </TooltipContent>
            </Tooltip>

            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  variant="outline"
                  size="icon"
                  className="h-7 w-7"
                  disabled={!nextSibling}
                  onClick={() =>
                    nextSibling && onNavigate(nextSibling.hierarchy_path)
                  }
                >
                  <ArrowDown className="h-3.5 w-3.5" />
                </Button>
              </TooltipTrigger>
              <TooltipContent>
                {nextSibling
                  ? `Next: ${nextSibling.hierarchy_path}`
                  : "No next"}
              </TooltipContent>
            </Tooltip>
          </div>
        </div>
      </div>

      <Separator />

      {/* Chunk content */}
      <div className="flex-1 min-h-0 overflow-y-auto overflow-x-hidden p-3">
        <div className="bg-muted/50 rounded-lg p-4 w-full">
          {contentPanel}
        </div>
      </div>
    </div>
  );
}
