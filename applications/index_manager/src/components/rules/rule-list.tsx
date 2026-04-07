"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { RuleValidation } from "./rule-validation";
import { RuleProgress } from "./rule-progress";
import { RuleHistory } from "./rule-history";
import { RuleSqlViewer } from "./rule-sql-viewer";
import type { Rule } from "@/lib/types";
import { Activity, Clock } from "lucide-react";

export function RuleList() {
  const [rules, setRules] = useState<Rule[]>([]);
  const [loading, setLoading] = useState(true);
  const [matchCounts, setMatchCounts] = useState<Record<string, number | null>>({});
  const [progressRuleIds, setProgressRuleIds] = useState<Set<string>>(new Set());
  const [historyRule, setHistoryRule] = useState<Rule | null>(null);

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

  const showProgress = useCallback((id: string) => {
    setProgressRuleIds((prev) => new Set(prev).add(id));
  }, []);

  const hideProgress = useCallback((id: string) => {
    setProgressRuleIds((prev) => {
      const next = new Set(prev);
      next.delete(id);
      return next;
    });
  }, []);

  if (loading) {
    return (
      <div className="space-y-4">
        {Array.from({ length: 3 }).map((_, i) => (
          <Skeleton key={i} className="h-32 w-full" />
        ))}
      </div>
    );
  }

  if (rules.length === 0) {
    return (
      <div className="text-center py-12 text-muted-foreground">
        No rules found.
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {rules.map((rule) => (
        <Card key={rule.id} className={!rule.active ? "opacity-60" : undefined}>
          <CardHeader className="pb-3">
            <div className="flex items-start justify-between">
              <div className="flex items-center gap-3">
                <div>
                  <CardTitle className="text-base">
                    {rule.name}
                    {matchCounts[rule.id] !== undefined && matchCounts[rule.id] !== null && (
                      <span className="ml-2 text-xs font-normal text-muted-foreground">
                        {matchCounts[rule.id]!.toLocaleString()} match{matchCounts[rule.id] !== 1 ? "es" : ""}
                      </span>
                    )}
                    {!rule.active && (
                      <Badge variant="outline" className="ml-2 text-xs font-normal">
                        inactive
                      </Badge>
                    )}
                    {rule.manual_migration_required && (
                      <Badge variant="destructive" className="ml-2 text-xs font-normal">
                        manual migration required
                      </Badge>
                    )}
                  </CardTitle>
                  {rule.description && (
                    <CardDescription>{rule.description}</CardDescription>
                  )}
                </div>
              </div>
              <div className="flex items-center gap-1">
                {!rule.manual_migration_required && <RuleValidation rule={rule} />}
                <Button
                  variant="ghost"
                  size="icon"
                  onClick={() => setHistoryRule(rule)}
                  title="Version history"
                >
                  <Clock className="h-4 w-4" />
                </Button>
                {!rule.manual_migration_required && (
                  <>
                    {!progressRuleIds.has(rule.id) && (
                      <Button
                        variant="ghost"
                        size="icon"
                        onClick={() => showProgress(rule.id)}
                        title="Monitor pipeline progress"
                      >
                        <Activity className="h-4 w-4" />
                      </Button>
                    )}
                  </>
                )}
              </div>
            </div>
          </CardHeader>
          <CardContent>
            <div className="flex flex-wrap gap-2 text-sm">
              <Badge variant="outline" className="font-mono text-xs">
                P{rule.priority}
              </Badge>
              <Badge variant="secondary" className="text-xs">
                v{rule.version_num}
              </Badge>
              <Badge variant={rule.rule_sql_mode === "select_v1" ? "secondary" : "outline"} className="text-xs">
                {rule.rule_sql_mode}
              </Badge>
              {rule.manual_migration_required && (
                <Badge variant="outline" className="text-xs">
                  blocked
                </Badge>
              )}
              {rule.steps.length > 0 ? (
                rule.steps.map((step) => {
                  const chunkTypes = (step.step_config as Record<string, unknown> | null)?.chunk_types as string[] | undefined;
                  return (
                    <Badge
                      key={step.step_id}
                      variant={step.enabled ? "secondary" : "outline"}
                    >
                      {step.step_id.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase())}
                      {!step.enabled && " (disabled)"}
                      {chunkTypes && chunkTypes.length > 0 && (
                        <span className="ml-1 font-normal text-muted-foreground">
                          ({chunkTypes.join(", ")})
                        </span>
                      )}
                    </Badge>
                  );
                })
              ) : (
                <Badge variant="outline">No steps</Badge>
              )}
            </div>
            <RuleSqlViewer
              sql={rule.match_sql ?? rule.legacy_where_sql}
              sqlLabel={rule.match_sql ? "match_sql" : "legacy_where_sql"}
              className="mt-3"
            />
            <RuleProgress
              ruleId={rule.id}
              active={progressRuleIds.has(rule.id)}
              onCollapse={() => hideProgress(rule.id)}
            />
          </CardContent>
        </Card>
      ))}

      {historyRule && (
        <RuleHistory
          key={historyRule.id}
          ruleId={historyRule.id}
          currentVersionNum={historyRule.version_num}
          open={!!historyRule}
          onOpenChange={(open) => { if (!open) setHistoryRule(null); }}
        />
      )}
    </div>
  );
}
