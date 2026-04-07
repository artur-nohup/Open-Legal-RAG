"use client";

import { useState } from "react";
import { ChevronDown, ChevronUp } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { cn } from "@/lib/utils";

interface RuleSqlViewerProps {
  sql: string | null;
  sqlLabel: string;
  defaultOpen?: boolean;
  className?: string;
}

export function RuleSqlViewer({
  sql,
  sqlLabel,
  defaultOpen = false,
  className,
}: RuleSqlViewerProps) {
  const [open, setOpen] = useState(defaultOpen);
  const trimmedSql = sql?.trim() ?? "";
  const lineCount = trimmedSql ? trimmedSql.split(/\r?\n/).length : 0;
  const preview =
    trimmedSql.split(/\r?\n/).find((line) => line.trim().length > 0) ?? "";

  return (
    <Collapsible
      open={open}
      onOpenChange={setOpen}
      className={cn("rounded-md border bg-muted/30", className)}
    >
      <div className="flex items-start justify-between gap-3 px-3 py-2">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <span className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
              {sqlLabel}
            </span>
            {trimmedSql && (
              <span className="text-[11px] text-muted-foreground">
                {lineCount} line{lineCount === 1 ? "" : "s"}
              </span>
            )}
          </div>
          <div className="mt-1 truncate font-mono text-xs text-muted-foreground">
            {preview || "No SQL stored for this rule."}
          </div>
        </div>
        {trimmedSql && (
          <CollapsibleTrigger asChild>
            <Button variant="ghost" size="sm" className="h-7 shrink-0 px-2 text-xs">
              {open ? "Hide SQL" : "Show SQL"}
              {open ? (
                <ChevronUp className="ml-1 h-3.5 w-3.5" />
              ) : (
                <ChevronDown className="ml-1 h-3.5 w-3.5" />
              )}
            </Button>
          </CollapsibleTrigger>
        )}
      </div>
      {trimmedSql && (
        <CollapsibleContent>
          <div className="border-t px-3 py-3">
            <pre className="max-h-72 overflow-auto whitespace-pre-wrap break-all rounded-md bg-background px-3 py-2 font-mono text-xs leading-5">
              {trimmedSql}
            </pre>
          </div>
        </CollapsibleContent>
      )}
    </Collapsible>
  );
}
