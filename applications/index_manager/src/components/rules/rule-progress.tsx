"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { PipelineValidationResult, PipelineStepValidation } from "@/lib/types";
import {
  ChevronDown,
  ChevronUp,
  Loader2,
  CheckCircle,
  XCircle,
  AlertTriangle,
} from "lucide-react";

const POLL_INTERVAL_MS = 4000;

interface RuleProgressProps {
  ruleId: string;
  /** When true, progress panel is open and polling starts immediately. */
  active: boolean;
  /** Called when the user collapses the panel. */
  onCollapse: () => void;
}

function pct(n: number, total: number) {
  return total === 0 ? 0 : Math.round((n / total) * 100);
}

function StepBar({ step }: { step: PipelineStepValidation }) {
  const total = step.shouldRunCount;
  if (total === 0) return null;

  const donePct = pct(step.doneCount, total);
  const errorPct = pct(step.errorCount, total);
  const stoppedPct = pct(step.stoppedCount, total);
  const finished = step.doneCount + step.errorCount + step.stoppedCount;
  const allDone = finished >= total;

  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between text-xs">
        <div className="flex items-center gap-1.5">
          {allDone ? (
            step.errorCount > 0 ? (
              <XCircle className="h-3 w-3 text-red-500" />
            ) : (
              <CheckCircle className="h-3 w-3 text-green-500" />
            )
          ) : (
            <Loader2 className="h-3 w-3 animate-spin text-muted-foreground" />
          )}
          <span className="font-medium">{step.step_display_name}</span>
        </div>
        <span className="text-muted-foreground tabular-nums">
          {finished}/{total}
        </span>
      </div>
      {/* Stacked bar */}
      <div className="relative h-2 w-full overflow-hidden rounded-full bg-muted">
        {/* Done segment */}
        <div
          className="absolute inset-y-0 left-0 bg-green-500 transition-all duration-500"
          style={{ width: `${donePct}%` }}
        />
        {/* Error segment */}
        <div
          className="absolute inset-y-0 bg-red-500 transition-all duration-500"
          style={{ left: `${donePct}%`, width: `${errorPct}%` }}
        />
        {/* Stopped segment */}
        <div
          className="absolute inset-y-0 bg-yellow-500 transition-all duration-500"
          style={{ left: `${donePct + errorPct}%`, width: `${stoppedPct}%` }}
        />
        {/* Pending = remaining bg-muted (implicit) */}
      </div>
      {/* Breakdown badges when there are errors or stopped */}
      {(step.errorCount > 0 || step.stoppedCount > 0) && (
        <div className="flex gap-1.5 pl-4">
          {step.doneCount > 0 && (
            <span className="text-[10px] text-green-600">{step.doneCount} done</span>
          )}
          {step.errorCount > 0 && (
            <span className="text-[10px] text-red-600">{step.errorCount} errors</span>
          )}
          {step.stoppedCount > 0 && (
            <span className="text-[10px] text-yellow-600">{step.stoppedCount} stopped</span>
          )}
        </div>
      )}
    </div>
  );
}

export function RuleProgress({ ruleId, active, onCollapse }: RuleProgressProps) {
  const [result, setResult] = useState<PipelineValidationResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [expanded, setExpanded] = useState(true);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const isComplete = useCallback((r: PipelineValidationResult | null) => {
    if (!r || r.steps.length === 0) return false;
    return r.steps.every(
      (s) => s.shouldRunCount === 0 || s.doneCount + s.errorCount + s.stoppedCount >= s.shouldRunCount
    );
  }, []);

  const poll = useCallback(async () => {
    try {
      setLoading(true);
      const res = await fetch("/api/rules/validate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ruleId }),
      });
      if (!res.ok) return;
      const data: PipelineValidationResult = await res.json();
      setResult(data);
    } catch {
      // Silently ignore poll errors — will retry next interval
    } finally {
      setLoading(false);
    }
  }, [ruleId]);

  useEffect(() => {
    if (!active) return;

    // Immediate first poll
    poll();

    const tick = () => {
      timerRef.current = setTimeout(async () => {
        await poll();
        // Schedule next tick (re-checks isComplete after state update in next render)
        tick();
      }, POLL_INTERVAL_MS);
    };
    tick();

    return () => {
      if (timerRef.current) clearTimeout(timerRef.current);
    };
  }, [active, poll]);

  // Stop polling once complete
  useEffect(() => {
    if (isComplete(result) && timerRef.current) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
  }, [result, isComplete]);

  if (!active) return null;

  const complete = isComplete(result);

  // Overall stats
  const totalDocs = result?.totalMatched ?? 0;
  const totalSteps = result?.steps.length ?? 0;
  const overallFinished = result?.steps.reduce(
    (sum, s) => sum + s.doneCount + s.errorCount + s.stoppedCount,
    0
  ) ?? 0;
  const overallTotal = result?.steps.reduce((sum, s) => sum + s.shouldRunCount, 0) ?? 0;
  const overallPct = pct(overallFinished, overallTotal);
  const hasErrors = result?.steps.some((s) => s.errorCount > 0) ?? false;

  return (
    <div className="mt-3 rounded-md border bg-muted/30 px-3 py-2">
      {/* Header row */}
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          {!result ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin text-muted-foreground" />
          ) : complete ? (
            hasErrors ? (
              <AlertTriangle className="h-3.5 w-3.5 text-yellow-500" />
            ) : (
              <CheckCircle className="h-3.5 w-3.5 text-green-500" />
            )
          ) : (
            <Loader2 className="h-3.5 w-3.5 animate-spin text-blue-500" />
          )}
          <span className="text-xs font-medium">
            {!result
              ? "Loading pipeline status..."
              : complete
                ? hasErrors
                  ? "Completed with errors"
                  : "All steps complete"
                : "Pipeline running..."}
          </span>
          {result && (
            <Badge variant="outline" className="text-[10px] px-1.5 py-0">
              {totalDocs} docs / {totalSteps} steps
            </Badge>
          )}
          {result && !complete && (
            <Badge variant="secondary" className="text-[10px] px-1.5 py-0 tabular-nums">
              {overallPct}%
            </Badge>
          )}
          {loading && result && (
            <Loader2 className="h-3 w-3 animate-spin text-muted-foreground" />
          )}
        </div>
        <div className="flex items-center gap-1">
          <Button
            variant="ghost"
            size="icon"
            className="h-6 w-6"
            onClick={() => setExpanded(!expanded)}
          >
            {expanded ? (
              <ChevronUp className="h-3.5 w-3.5" />
            ) : (
              <ChevronDown className="h-3.5 w-3.5" />
            )}
          </Button>
          <Button
            variant="ghost"
            size="sm"
            className="h-6 text-[10px] px-2"
            onClick={onCollapse}
          >
            Dismiss
          </Button>
        </div>
      </div>

      {/* Expanded detail */}
      {expanded && result && (
        <div className="mt-2 space-y-2">
          {result.steps.map((step) => (
            <StepBar key={step.step_id} step={step} />
          ))}
          {result.steps.length === 0 && (
            <div className="text-xs text-muted-foreground py-1">
              No step state found yet. Waiting for pipeline to start...
            </div>
          )}
          <div className="text-[10px] text-muted-foreground pt-1">
            Last updated: {new Date(result.validatedAt).toLocaleTimeString()}
            {!complete && " — auto-refreshing every 4s"}
          </div>
        </div>
      )}
    </div>
  );
}
