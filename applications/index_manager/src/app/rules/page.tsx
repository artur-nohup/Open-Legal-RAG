"use client";

import { RuleList } from "@/components/rules/rule-list";

export default function RulesPage() {
  return (
    <div className="space-y-6">
      <div className="space-y-1">
        <h1 className="text-2xl font-bold">Rules</h1>
        <p className="text-sm text-muted-foreground">
          Rules are read-only in the UI. Create and edit them through the API or MCP using `match_sql`.
        </p>
      </div>
      <RuleList />
    </div>
  );
}
