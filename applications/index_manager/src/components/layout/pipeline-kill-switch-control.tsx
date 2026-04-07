"use client";

import { useState } from "react";
import { toast } from "sonner";
import { AlertTriangle, Loader2, Shield } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Separator } from "@/components/ui/separator";
import { Textarea } from "@/components/ui/textarea";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import type {
  KillSwitchExecuteResult,
  KillSwitchPreview,
  KillSwitchReleaseResult,
} from "@/lib/types";

const PIPELINE_KILL_SWITCH_KEY_HEADER = "x-pipeline-kill-switch-key";
const PIPELINE_KILL_SWITCH_SOURCE_HEADER = "x-pipeline-kill-switch-source";

type KillSwitchAction = "preview" | "execute" | "release";
type KillSwitchApiError = Error & { preview?: KillSwitchPreview };

async function readJson(response: Response): Promise<unknown> {
  const text = await response.text();
  if (!text) {
    return null;
  }

  try {
    return JSON.parse(text) as unknown;
  } catch {
    return text;
  }
}

async function requestKillSwitch<T>(
  path: string,
  authKey: string,
  init: RequestInit
): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: {
      ...(init.headers ?? {}),
      [PIPELINE_KILL_SWITCH_KEY_HEADER]: authKey,
      [PIPELINE_KILL_SWITCH_SOURCE_HEADER]: "index_manager_ui",
    },
  });

  const data = await readJson(response);
  if (!response.ok) {
    const payload = data && typeof data === "object" ? data as Record<string, unknown> : null;
    const message =
      typeof payload?.error === "string" && payload.error.trim()
        ? payload.error.trim()
        : `HTTP ${response.status}`;
    const error = new Error(message) as KillSwitchApiError;
    if (payload?.preview && typeof payload.preview === "object") {
      error.preview = payload.preview as KillSwitchPreview;
    }
    throw error;
  }

  return data as T;
}

export function PipelineKillSwitchControl() {
  const [open, setOpen] = useState(false);
  const [authKey, setAuthKey] = useState("");
  const [preview, setPreview] = useState<KillSwitchPreview | null>(null);
  const [reason, setReason] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [activeAction, setActiveAction] = useState<KillSwitchAction | null>(null);

  const totalQueueMessages = preview?.worker_queues.reduce(
    (sum, queue) => sum + (queue.approximate_messages ?? 0),
    0
  ) ?? 0;
  const runningWorkerCount = preview?.worker_apps.filter((app) => !app.stopped).length ?? 0;

  function resetState() {
    setAuthKey("");
    setPreview(null);
    setReason("");
    setConfirmation("");
    setError(null);
    setActiveAction(null);
  }

  function handleOpenChange(nextOpen: boolean) {
    setOpen(nextOpen);
    if (!nextOpen) {
      resetState();
    }
  }

  async function loadPreview() {
    const trimmedAuthKey = authKey.trim();
    if (!trimmedAuthKey) {
      setError("Auth key is required.");
      return;
    }

    setActiveAction("preview");
    setError(null);

    try {
      const nextPreview = await requestKillSwitch<KillSwitchPreview>(
        "/api/pipeline/kill-switch",
        trimmedAuthKey,
        { method: "GET" }
      );
      setPreview(nextPreview);
      toast.success("Pipeline control state loaded.");
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : "Failed to load pipeline control state.");
    } finally {
      setActiveAction(null);
    }
  }

  async function executeKillSwitch() {
    const trimmedAuthKey = authKey.trim();
    const trimmedReason = reason.trim();
    const trimmedConfirmation = confirmation.trim();

    if (!trimmedAuthKey || !trimmedReason || !trimmedConfirmation) {
      setError("Auth key, reason, and confirmation are required.");
      return;
    }

    setActiveAction("execute");
    setError(null);

    try {
      const result = await requestKillSwitch<KillSwitchExecuteResult>(
        "/api/pipeline/kill-switch",
        trimmedAuthKey,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            reason: trimmedReason,
            confirmation: trimmedConfirmation,
          }),
        }
      );
      setPreview(result.preview);
      setConfirmation("");
      toast.success("Pipeline kill switch executed.");
    } catch (requestError) {
      if (requestError instanceof Error) {
        const killSwitchError = requestError as KillSwitchApiError;
        if (killSwitchError.preview) {
          setPreview(killSwitchError.preview);
        }
        setError(killSwitchError.message);
      } else {
        setError("Failed to execute kill switch.");
      }
    } finally {
      setActiveAction(null);
    }
  }

  async function releaseKillSwitch() {
    const trimmedAuthKey = authKey.trim();
    if (!trimmedAuthKey) {
      setError("Auth key is required.");
      return;
    }

    setActiveAction("release");
    setError(null);

    try {
      await requestKillSwitch<KillSwitchReleaseResult>(
        "/api/pipeline/kill-switch",
        trimmedAuthKey,
        { method: "DELETE" }
      );
      const nextPreview = await requestKillSwitch<KillSwitchPreview>(
        "/api/pipeline/kill-switch",
        trimmedAuthKey,
        { method: "GET" }
      );
      setPreview(nextPreview);
      toast.success("Pipeline kill switch released.");
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : "Failed to release kill switch.");
    } finally {
      setActiveAction(null);
    }
  }

  return (
    <>
      <TooltipProvider delayDuration={150}>
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              variant="ghost"
              size="icon-sm"
              className="ml-auto text-muted-foreground"
              onClick={() => handleOpenChange(true)}
              aria-label="Pipeline control"
            >
              <Shield className="h-4 w-4" />
            </Button>
          </TooltipTrigger>
          <TooltipContent side="bottom">Pipeline control</TooltipContent>
        </Tooltip>
      </TooltipProvider>

      <Dialog open={open} onOpenChange={handleOpenChange}>
        <DialogContent className="sm:max-w-xl">
          <DialogHeader>
            <DialogTitle>Pipeline Control</DialogTitle>
            <DialogDescription>
              Preview the current blast radius, then use the auth key and confirmation phrase to stop the pipeline.
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-4">
            <div className="rounded-md border bg-muted/40 p-3 text-sm text-muted-foreground">
              This panel stays intentionally quiet in the UI. The auth key is required for preview, execute, and release, and it is cleared when you close the dialog.
            </div>

            <div className="space-y-2">
              <Label htmlFor="pipeline-kill-switch-auth-key">Auth key</Label>
              <Input
                id="pipeline-kill-switch-auth-key"
                type="password"
                value={authKey}
                onChange={(event) => setAuthKey(event.target.value)}
                placeholder="Enter pipeline kill switch key"
                autoComplete="off"
              />
            </div>

            <div className="flex items-center justify-between gap-3 rounded-md border p-3">
              <div className="space-y-1">
                <div className="text-sm font-medium">Current state</div>
                {preview ? (
                  <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                    <Badge variant={preview.control.is_halted ? "destructive" : "secondary"}>
                      {preview.control.is_halted ? "halted" : "active"}
                    </Badge>
                    <span>{preview.sql.unfinished_rows.toLocaleString()} unfinished rows</span>
                    <span>{runningWorkerCount} running workers</span>
                    <span>{totalQueueMessages} queued messages</span>
                  </div>
                ) : (
                  <div className="text-xs text-muted-foreground">
                    Load preview to see queue depth, running workers, and SQL state.
                  </div>
                )}
              </div>
              <Button
                variant="outline"
                onClick={loadPreview}
                disabled={activeAction !== null}
              >
                {activeAction === "preview" ? <Loader2 className="animate-spin" /> : null}
                Load preview
              </Button>
            </div>

            {preview && (
              <>
                <Separator />

                <div className="grid gap-3 sm:grid-cols-2">
                  <div className="rounded-md border p-3">
                    <div className="text-xs uppercase tracking-wide text-muted-foreground">Confirmation phrase</div>
                    <div className="mt-1 font-mono text-sm">{preview.confirmation_phrase}</div>
                    <div className="mt-2 text-xs text-muted-foreground">
                      This value changes when the blast radius changes.
                    </div>
                  </div>
                  <div className="rounded-md border p-3">
                    <div className="text-xs uppercase tracking-wide text-muted-foreground">Bridge signal</div>
                    <div className="mt-1 text-sm">
                      {preview.bridge_signal_queue?.approximate_messages ?? 0} queued signals
                    </div>
                    <div className="mt-2 text-xs text-muted-foreground">
                      pipeline_queue rows: {preview.sql.pipeline_queue_rows.toLocaleString()}
                    </div>
                  </div>
                </div>

                <div className="rounded-md border border-amber-500/30 bg-amber-500/10 p-3 text-sm">
                  <div className="flex items-start gap-2">
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
                    <div className="space-y-1">
                      <div className="font-medium text-foreground">Execute only after reviewing the preview</div>
                      <div className="text-muted-foreground">
                        The kill switch stops worker apps, cancels unfinished SQL work, deletes unprocessed queue rows, and clears the worker queues.
                      </div>
                    </div>
                  </div>
                </div>

                <div className="space-y-2">
                  <Label htmlFor="pipeline-kill-switch-reason">Reason</Label>
                  <Textarea
                    id="pipeline-kill-switch-reason"
                    value={reason}
                    onChange={(event) => setReason(event.target.value)}
                    placeholder="Why are you halting the pipeline?"
                    rows={3}
                  />
                </div>

                <div className="space-y-2">
                  <Label htmlFor="pipeline-kill-switch-confirmation">Confirmation phrase</Label>
                  <Input
                    id="pipeline-kill-switch-confirmation"
                    value={confirmation}
                    onChange={(event) => setConfirmation(event.target.value)}
                    placeholder="Type the confirmation phrase exactly"
                    autoComplete="off"
                  />
                </div>
              </>
            )}

            {error ? (
              <div className="rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm text-destructive">
                {error}
              </div>
            ) : null}
          </div>

          <DialogFooter className="sm:justify-between">
            <div className="flex items-center gap-2">
              {preview?.control.is_halted ? (
                <Button
                  variant="outline"
                  onClick={releaseKillSwitch}
                  disabled={activeAction !== null}
                >
                  {activeAction === "release" ? <Loader2 className="animate-spin" /> : null}
                  Release halt
                </Button>
              ) : null}
            </div>
            <div className="flex items-center gap-2">
              <Button variant="outline" onClick={() => handleOpenChange(false)} disabled={activeAction !== null}>
                Close
              </Button>
              <Button
                variant="destructive"
                onClick={executeKillSwitch}
                disabled={activeAction !== null || !preview}
              >
                {activeAction === "execute" ? <Loader2 className="animate-spin" /> : null}
                Execute kill switch
              </Button>
            </div>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
