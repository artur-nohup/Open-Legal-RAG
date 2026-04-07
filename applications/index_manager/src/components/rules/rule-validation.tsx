"use client";

import { useCallback, useState } from "react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
  DialogFooter,
} from "@/components/ui/dialog";
import type { Rule, PipelineValidationResult } from "@/lib/types";
import {
  ShieldCheck,
  CheckCircle,
  XCircle,
  RefreshCw,
  Loader2,
} from "lucide-react";

interface RuleValidationProps {
  rule: Rule;
  /** Controlled open state -- when provided, no trigger button is rendered. */
  open?: boolean;
  /** Called when the dialog wants to close (controlled mode). */
  onOpenChange?: (open: boolean) => void;
}

type Phase = "idle" | "loading" | "done" | "error";

export function RuleValidation({ rule, open: controlledOpen, onOpenChange: controlledOnOpenChange }: RuleValidationProps) {
  const isControlled = controlledOpen !== undefined;
  const [internalOpen, setInternalOpen] = useState(false);
  const open = isControlled ? controlledOpen : internalOpen;
  const setOpen = isControlled
    ? (v: boolean) => controlledOnOpenChange?.(v)
    : setInternalOpen;
  const [phase, setPhase] = useState<Phase>("idle");
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<PipelineValidationResult | null>(null);

  const runValidation = useCallback(async () => {
    setPhase("loading");
    setError(null);
    setResult(null);

    try {
      const res = await fetch("/api/rules/validate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ruleId: rule.id }),
      });

      if (!res.ok) {
        const data = await res.json();
        throw new Error(data.error || "Validation failed");
      }

      const data: PipelineValidationResult = await res.json();
      setResult(data);
      setPhase("done");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unknown error");
      setPhase("error");
    }
  }, [rule.id]);

  const handleOpen = (isOpen: boolean) => {
    setOpen(isOpen);
    if (isOpen) {
      runValidation();
    }
  };

  const loading = phase === "loading";
  const allHealthy = result?.steps.every((s) => s.errorCount === 0) ?? false;

  return (
    <Dialog open={open} onOpenChange={handleOpen}>
      {!isControlled && (
        <DialogTrigger asChild>
          <Button variant="ghost" size="icon" title="Validate rule">
            <ShieldCheck className="h-4 w-4" />
          </Button>
        </DialogTrigger>
      )}
      <DialogContent className="sm:max-w-2xl max-h-[85vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Validate: {rule.name}</DialogTitle>
        </DialogHeader>

        {error && (
          <div className="text-destructive text-sm py-4">Error: {error}</div>
        )}

        {loading && (
          <div className="flex items-center gap-2 py-4 text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin" />
            <span className="text-sm">Querying database...</span>
          </div>
        )}

        {result && (
          <div className="space-y-4">
            <div className="flex items-center gap-2">
              {allHealthy ? (
                <CheckCircle className="h-4 w-4 text-green-600" />
              ) : (
                <XCircle className="h-4 w-4 text-red-600" />
              )}
              <span className="font-medium text-sm">
                {result.totalMatched.toLocaleString()} documents matched
              </span>
            </div>

            {result.steps.length === 0 && (
              <div className="text-sm text-muted-foreground py-2">
                No step state found for this rule. Has it been applied?
              </div>
            )}

            <div className="space-y-3">
              {result.steps.map((step) => (
                <div key={step.step_id} className="space-y-1">
                  <div className="flex items-center gap-2">
                    {step.errorCount === 0 ? (
                      <CheckCircle className="h-3.5 w-3.5 text-green-600" />
                    ) : (
                      <XCircle className="h-3.5 w-3.5 text-red-600" />
                    )}
                    <span className="text-sm font-medium">{step.step_display_name}</span>
                    <Badge variant={step.enabled ? "secondary" : "outline"} className="text-xs">
                      {step.enabled ? "enabled" : "not enabled"}
                    </Badge>
                  </div>
                  <div className="flex flex-wrap gap-2 pl-6">
                    <Badge variant="outline">
                      {step.shouldRunCount.toLocaleString()} queued
                    </Badge>
                    {step.doneCount > 0 && (
                      <Badge variant="secondary">
                        {step.doneCount.toLocaleString()} done
                      </Badge>
                    )}
                    {step.errorCount > 0 && (
                      <Badge variant="destructive">
                        {step.errorCount.toLocaleString()} errors
                      </Badge>
                    )}
                    {step.stoppedCount > 0 && (
                      <Badge variant="destructive">
                        {step.stoppedCount.toLocaleString()} stopped
                      </Badge>
                    )}
                  </div>
                </div>
              ))}
            </div>

            <div className="text-xs text-muted-foreground">
              Validated at {new Date(result.validatedAt).toLocaleString()}
            </div>
          </div>
        )}

        <DialogFooter>
          <Button
            variant="outline"
            size="sm"
            onClick={runValidation}
            disabled={loading}
          >
            {loading ? (
              <Loader2 className="mr-1 h-3 w-3 animate-spin" />
            ) : (
              <RefreshCw className="mr-1 h-3 w-3" />
            )}
            Re-validate
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
