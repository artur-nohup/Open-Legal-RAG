"use client";

import { useEffect, useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import type { StatsResponse } from "@/lib/types";
import { FileText, HelpCircle, Loader2, CheckCircle, AlertCircle, StopCircle } from "lucide-react";

const statusConfig = [
  {
    key: "total" as const,
    label: "Total Documents",
    icon: FileText,
    color: "text-foreground",
  },
  {
    key: "unmatched" as const,
    label: "Unmatched",
    icon: HelpCircle,
    color: "text-muted-foreground",
  },
  {
    key: "processing" as const,
    label: "Processing",
    icon: Loader2,
    color: "text-blue-600",
  },
  {
    key: "complete" as const,
    label: "Complete",
    icon: CheckCircle,
    color: "text-green-600",
  },
  {
    key: "error" as const,
    label: "Error",
    icon: AlertCircle,
    color: "text-red-600",
  },
  {
    key: "stopped" as const,
    label: "Stopped",
    icon: StopCircle,
    color: "text-yellow-600",
  },
];

export function StatsCards() {
  const [stats, setStats] = useState<StatsResponse | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    fetch("/api/stats")
      .then((r) => r.json())
      .then((data) => {
        if (data && typeof data.total === "number") setStats(data);
      })
      .catch(console.error)
      .finally(() => setLoading(false));
  }, []);

  return (
    <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-6">
      {statusConfig.map(({ key, label, icon: Icon, color }) => (
        <Card key={key}>
          <CardHeader className="flex flex-row items-center justify-between pb-2">
            <CardTitle className="text-sm font-medium">{label}</CardTitle>
            <Icon className={`h-4 w-4 ${color}`} />
          </CardHeader>
          <CardContent>
            {loading ? (
              <Skeleton className="h-8 w-20" />
            ) : (
              <div className="text-2xl font-bold">
                {stats?.[key]?.toLocaleString() ?? "\u2014"}
              </div>
            )}
          </CardContent>
        </Card>
      ))}
    </div>
  );
}
