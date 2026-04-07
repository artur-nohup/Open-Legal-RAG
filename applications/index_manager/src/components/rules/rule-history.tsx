"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogFooter,
} from "@/components/ui/dialog";
import type { RuleVersion } from "@/lib/types";
import { Loader2, ChevronDown, ChevronUp } from "lucide-react";

interface RuleHistoryProps {
  ruleId: string;
  currentVersionNum: number;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

export function RuleHistory({ ruleId, currentVersionNum, open, onOpenChange }: RuleHistoryProps) {
  const [versions, setVersions] = useState<RuleVersion[] | null>(null);
  const [expandedVersion, setExpandedVersion] = useState<number | null>(null);

  useEffect(() => {
    if (!open) return;

    fetch(`/api/rules/${ruleId}/versions`)
      .then((res) => res.json())
      .then((data) => {
        setVersions(Array.isArray(data) ? data : []);
      })
      .catch(console.error)
  }, [open, ruleId]);

  const loading = versions === null;
  const loadedVersions = versions ?? [];

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-2xl max-h-[85vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Version History</DialogTitle>
        </DialogHeader>

        {loading && (
          <div className="flex items-center gap-2 py-4 text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin" />
            Loading history...
          </div>
        )}

        {!loading && loadedVersions.length === 0 && (
          <div className="text-sm text-muted-foreground py-4">No version history found.</div>
        )}

        <div className="space-y-2">
          {loadedVersions.map((version) => {
            const isCurrent = version.version_num === currentVersionNum;
            const isExpanded = expandedVersion === version.version_num;

            return (
              <div
                key={version.version_id}
                className={`rounded-md border p-3 ${isCurrent ? "border-primary bg-muted/30" : ""}`}
              >
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <Badge variant={isCurrent ? "default" : "outline"}>
                      v{version.version_num}
                    </Badge>
                    <span className="text-sm font-medium">{version.name}</span>
                    {isCurrent && (
                      <Badge variant="secondary" className="text-xs">current</Badge>
                    )}
                    <span className="text-xs text-muted-foreground">
                      {new Date(version.created_at).toLocaleString()}
                    </span>
                  </div>
                  <div className="flex items-center gap-1">
                    <Button
                      variant="ghost"
                      size="icon"
                      className="h-7 w-7"
                      onClick={() => setExpandedVersion(isExpanded ? null : version.version_num)}
                    >
                      {isExpanded ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
                    </Button>
                  </div>
                </div>

                {isExpanded && (
                  <div className="mt-3 space-y-2">
                    <div>
                      <span className="text-xs font-medium text-muted-foreground">Priority:</span>
                      <span className="text-xs ml-1">{version.priority}</span>
                    </div>
                    <div>
                      <span className="text-xs font-medium text-muted-foreground">Active:</span>
                      <span className="text-xs ml-1">{version.is_active ? "Yes" : "No"}</span>
                    </div>
                    <div>
                      <span className="text-xs font-medium text-muted-foreground">SQL mode:</span>
                      <span className="text-xs ml-1">{version.rule_sql_mode}</span>
                    </div>
                    <div>
                      <span className="text-xs font-medium text-muted-foreground">
                        {version.match_sql ? "match_sql:" : "legacy_where_sql:"}
                      </span>
                      <pre className="text-xs font-mono bg-muted rounded p-2 mt-1 overflow-x-auto">
                        {version.match_sql ?? version.legacy_where_sql ?? ""}
                      </pre>
                    </div>
                    <div>
                      <span className="text-xs font-medium text-muted-foreground">Steps:</span>
                      <div className="flex flex-wrap gap-1 mt-1">
                        {version.steps.map((step) => (
                          <Badge key={step.step_id} variant={step.enabled ? "secondary" : "outline"}>
                            {step.step_id.replace(/_/g, " ")}
                            {!step.enabled && " (disabled)"}
                          </Badge>
                        ))}
                      </div>
                    </div>
                    {version.description && (
                      <div>
                        <span className="text-xs font-medium text-muted-foreground">Description:</span>
                        <span className="text-xs ml-1">{version.description}</span>
                      </div>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Close</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
