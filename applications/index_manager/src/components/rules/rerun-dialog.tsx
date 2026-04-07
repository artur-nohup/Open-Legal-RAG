"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogFooter,
} from "@/components/ui/dialog";
import type { Rule, PipelineStep } from "@/lib/types";
import { Loader2, RotateCcw, AlertTriangle } from "lucide-react";

interface RerunDialogProps {
  rule: Rule;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onRerun: () => void;
}

export function RerunDialog({ rule, open, onOpenChange, onRerun }: RerunDialogProps) {
  const [selectedSteps, setSelectedSteps] = useState<Set<string>>(new Set());
  const [availableSteps, setAvailableSteps] = useState<PipelineStep[]>([]);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<{ reset_count: number } | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Fetch available steps when dialog opens
  const handleOpenChange = (isOpen: boolean) => {
    onOpenChange(isOpen);
    if (isOpen) {
      setSelectedSteps(new Set());
      setResult(null);
      setError(null);
      fetch("/api/pipeline-steps")
        .then((res) => res.json())
        .then((data) => {
          if (Array.isArray(data)) setAvailableSteps(data);
        })
        .catch(console.error);
    }
  };

  // Only show steps that are in this rule
  const ruleStepIds = new Set(rule.steps.map((s) => s.step_id));

  const toggleStep = (stepId: string) => {
    setSelectedSteps((prev) => {
      const next = new Set(prev);
      if (next.has(stepId)) next.delete(stepId);
      else next.add(stepId);
      return next;
    });
  };

  const handleRerun = async () => {
    if (selectedSteps.size === 0) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch("/api/rules/rerun", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          rule_id: rule.id,
          step_ids: Array.from(selectedSteps),
        }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error((err as { error?: string }).error || "Re-run failed");
      }
      const data = await res.json();
      setResult(data);
      onRerun();
    } catch (e) {
      setError(e instanceof Error ? e.message : "An error occurred");
    } finally {
      setLoading(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Re-run Steps: {rule.name}</DialogTitle>
        </DialogHeader>

        <div className="space-y-4">
          <div className="flex items-start gap-2 text-sm text-muted-foreground bg-muted/50 rounded-md p-3">
            <AlertTriangle className="h-4 w-4 mt-0.5 shrink-0" />
            <span>Selected steps and their downstream dependents will be reset and re-queued.</span>
          </div>

          <div className="space-y-2">
            <Label>Select steps to re-run</Label>
            {availableSteps
              .filter((step) => ruleStepIds.has(step.step_id))
              .map((step) => (
                <div key={step.step_id} className="flex items-center gap-2">
                  <Checkbox
                    id={`rerun-${step.step_id}`}
                    checked={selectedSteps.has(step.step_id)}
                    onCheckedChange={() => toggleStep(step.step_id)}
                  />
                  <Label htmlFor={`rerun-${step.step_id}`} className="cursor-pointer font-normal">
                    {step.display_name}
                  </Label>
                </div>
              ))}
          </div>

          {error && <div className="text-sm text-destructive">{error}</div>}

          {result && (
            <div className="text-sm text-green-600">
              Reset {result.reset_count} document-step entries. Pipeline will re-process them.
            </div>
          )}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            {result ? "Close" : "Cancel"}
          </Button>
          {!result && (
            <Button
              onClick={handleRerun}
              disabled={selectedSteps.size === 0 || loading}
            >
              {loading ? <Loader2 className="mr-1 h-4 w-4 animate-spin" /> : <RotateCcw className="mr-1 h-4 w-4" />}
              Re-run
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
