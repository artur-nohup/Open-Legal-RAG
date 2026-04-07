"use client";

import { useCallback, useEffect, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ScrollArea } from "@/components/ui/scroll-area";
import { RuleValidation } from "./rule-validation";
import type { Rule } from "@/lib/types";
import { ShieldCheck } from "lucide-react";

interface ExploreRuleListProps {
  selectedRuleId: string | null;
  onSelectRule: (ruleId: string | null) => void;
}

export function ExploreRuleList({
  selectedRuleId,
  onSelectRule,
}: ExploreRuleListProps) {
  const [rules, setRules] = useState<Rule[]>([]);
  const [loading, setLoading] = useState(true);
  const [validatingRule, setValidatingRule] = useState<Rule | null>(null);
  const [matchCounts, setMatchCounts] = useState<Record<string, number | null>>({});

  const fetchCounts = useCallback(async () => {
    try {
      const res = await fetch("/api/rules/counts");
      const data = await res.json();
      if (data && typeof data === "object" && !data.error) {
        setMatchCounts(data);
      }
    } catch (e) {
      console.error(e);
    }
  }, []);

  const fetchRules = useCallback(async () => {
    try {
      const res = await fetch("/api/rules");
      const data = await res.json();
      setRules(Array.isArray(data) ? data : []);
    } catch (e) {
      console.error(e);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchRules();
    fetchCounts();
  }, [fetchRules, fetchCounts]);

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between border-b px-3 py-2">
        <h2 className="text-sm font-semibold">Rules</h2>
        <span className="text-[11px] text-muted-foreground">Read-only UI</span>
      </div>
      <ScrollArea className="flex-1">
        <div className="p-1">
          {loading ? (
            Array.from({ length: 5 }).map((_, i) => (
              <Skeleton key={i} className="mb-1 h-12 w-full" />
            ))
          ) : rules.length === 0 ? (
            <div className="py-8 text-center text-xs text-muted-foreground">
              No rules found.
            </div>
          ) : (
            rules.map((rule) => (
              <div
                key={rule.id}
                className={`group flex items-start rounded-md text-left text-sm transition-colors hover:bg-accent ${
                  selectedRuleId === rule.id ? "bg-accent" : ""
                } ${!rule.active ? "opacity-50" : ""}`}
              >
                <button
                  className="flex-1 min-w-0 px-3 py-2"
                  onClick={() => onSelectRule(rule.id)}
                >
                  <div className="flex items-center gap-2">
                    <span className="truncate font-medium">{rule.name}</span>
                    {!rule.active && (
                      <Badge
                        variant="outline"
                        className="text-[10px] shrink-0"
                      >
                        off
                      </Badge>
                    )}
                    {rule.manual_migration_required && (
                      <Badge variant="destructive" className="text-[10px] shrink-0">
                        legacy
                      </Badge>
                    )}
                  </div>
                  <div className="mt-0.5 flex items-center gap-1">
                    {rule.steps.map((step) => (
                      <Badge
                        key={step.step_id}
                        variant="secondary"
                        className="text-[10px] px-1 py-0"
                      >
                        {step.step_id.charAt(0).toUpperCase()}
                      </Badge>
                    ))}
                    {matchCounts[rule.id] !== undefined && matchCounts[rule.id] !== null && (
                      <span className="text-[10px] text-muted-foreground">
                        {matchCounts[rule.id]!.toLocaleString()} docs
                      </span>
                    )}
                  </div>
                </button>
                {!rule.manual_migration_required && (
                  <Button
                    variant="ghost"
                    size="icon"
                    className="h-7 w-7 mt-1.5 mr-1 shrink-0 opacity-0 group-hover:opacity-100"
                    onClick={() => setValidatingRule(rule)}
                  >
                    <ShieldCheck className="h-3.5 w-3.5" />
                  </Button>
                )}
              </div>
            ))
          )}
        </div>
      </ScrollArea>

      {validatingRule && (
        <RuleValidation
          rule={validatingRule}
          open
          onOpenChange={(v) => {
            if (!v) setValidatingRule(null);
          }}
        />
      )}
    </div>
  );
}
