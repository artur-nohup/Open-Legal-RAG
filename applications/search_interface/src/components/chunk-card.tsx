"use client";

import { useEffect, useRef, useState } from "react";
import { Copy, Check, Download, FileText } from "lucide-react";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { SearchResult } from "@/lib/types";

function HighlightSnippet({ fragment }: { fragment: string }) {
  const parts = fragment.split(/(<em>[\s\S]*?<\/em>)/g).filter(Boolean);

  return (
    <>
      {parts.map((part, index) => {
        const isHighlighted = part.startsWith("<em>") && part.endsWith("</em>");
        const text = isHighlighted ? part.slice(4, -5) : part;

        return isHighlighted ? (
          <mark
            key={`${fragment}-${index}`}
            className="rounded-sm bg-amber-200 px-0.5 text-inherit"
          >
            {text}
          </mark>
        ) : (
          <span key={`${fragment}-${index}`}>{text}</span>
        );
      })}
    </>
  );
}

interface ChunkCardProps {
  result: SearchResult;
  isSelected: boolean;
  onClick: () => void;
  onDownloadOriginalDocument: () => void;
}

export function ChunkCard({
  result,
  isSelected,
  onClick,
  onDownloadOriginalDocument,
}: ChunkCardProps) {
  const cardRef = useRef<HTMLDivElement>(null);
  const [copied, setCopied] = useState(false);
  const { chunk } = result;

  useEffect(() => {
    if (isSelected && cardRef.current) {
      cardRef.current.scrollIntoView({ block: "nearest" });
    }
  }, [isSelected]);

  const handleCopy = async (e: React.MouseEvent) => {
    e.stopPropagation();
    await navigator.clipboard.writeText(chunk.content);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const handleDownload = (e: React.MouseEvent) => {
    e.stopPropagation();
    onDownloadOriginalDocument();
  };

  const headingLineCount = chunk.heading_line_count ?? 0;
  const contentLines = chunk.content.split("\n");
  const headingText =
    headingLineCount > 0
      ? contentLines.slice(0, headingLineCount).join("\n").trim()
      : "";
  const bodyText =
    headingLineCount > 0
      ? contentLines.slice(headingLineCount).join("\n").trim()
      : chunk.content.trim();
  const truncatedBody =
    bodyText.length > 120 ? bodyText.substring(0, 120) + "..." : bodyText;
  const highlightSnippets = result.highlights.filter(Boolean).slice(0, 2);

  const chunkTypeColor: Record<string, string> = {
    HEADER: "bg-blue-100 text-blue-800",
    CLAUSE: "bg-primary/10 text-primary",
    FOOTER: "bg-gray-100 text-gray-800",
  };

  return (
    <Card
      ref={cardRef}
      className={`w-full min-w-0 cursor-pointer transition-[border-color,box-shadow] hover:shadow-md ${
        isSelected
          ? "border-primary shadow-md ring-1 ring-inset ring-primary/25"
          : "hover:border-primary/35"
      }`}
      onClick={onClick}
    >
      <CardContent className="p-3 space-y-2 overflow-hidden">
        <div className="flex items-start justify-between gap-2">
          <div className="flex items-center gap-2 flex-wrap min-w-0">
            {chunk.chunk_type && (
              <Badge
                variant="secondary"
                className={chunkTypeColor[chunk.chunk_type] || ""}
              >
                {chunk.chunk_type}
              </Badge>
            )}
            <Badge variant="outline" className="font-mono text-xs">
              {chunk.hierarchy_path}
            </Badge>
          </div>
          <div className="flex items-center gap-1 shrink-0">
            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  variant="ghost"
                  size="icon"
                  className="h-7 w-7"
                  onClick={handleDownload}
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
                  onClick={handleCopy}
                >
                  {copied ? (
                    <Check className="h-3.5 w-3.5 text-green-600" />
                  ) : (
                    <Copy className="h-3.5 w-3.5" />
                  )}
                </Button>
              </TooltipTrigger>
              <TooltipContent>Copy chunk text</TooltipContent>
            </Tooltip>
          </div>
        </div>

        {highlightSnippets.length > 0 ? (
          <div
            className="space-y-1 text-sm leading-relaxed whitespace-pre-wrap break-words"
            style={{ overflowWrap: "anywhere" }}
          >
            {headingText && <p className="font-semibold">{headingText}</p>}
            {highlightSnippets.map((snippet, index) => (
              <p key={`${chunk.id}-highlight-${index}`} className="text-foreground/90">
                <HighlightSnippet fragment={snippet} />
              </p>
            ))}
          </div>
        ) : (
          <div
            className="text-sm leading-relaxed whitespace-pre-wrap break-words"
            style={{ overflowWrap: "anywhere" }}
          >
            {headingText && <p className="font-semibold">{headingText}</p>}
            <p>{truncatedBody}</p>
          </div>
        )}

        <div className="flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground">
          <FileText className="h-3 w-3" />
          <span className="min-w-0 truncate">{chunk.document_title}</span>
        </div>
      </CardContent>
    </Card>
  );
}
