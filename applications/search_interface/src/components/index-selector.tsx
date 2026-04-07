"use client";

import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Database, Loader2 } from "lucide-react";

export interface IndexInfo {
  name: string;
  docsCount: number;
  storeSize: string;
  health: string;
}

interface IndexSelectorProps {
  indices: IndexInfo[];
  selectedIndex: string | null;
  onIndexChange: (name: string) => void;
  loading?: boolean;
}

function healthColor(health: string) {
  if (health === "green") return "bg-green-500";
  if (health === "yellow") return "bg-yellow-500";
  return "bg-red-500";
}

export function IndexSelector({
  indices,
  selectedIndex,
  onIndexChange,
  loading,
}: IndexSelectorProps) {
  const selected = indices.find((i) => i.name === selectedIndex);

  if (loading) {
    return (
      <div className="flex items-center justify-center px-3 shrink-0">
        <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />
      </div>
    );
  }

  if (indices.length === 0) {
    return (
      <div className="flex items-center justify-center px-3 shrink-0">
        <Database className="h-4 w-4 text-muted-foreground" />
      </div>
    );
  }

  return (
    <Select value={selectedIndex ?? undefined} onValueChange={onIndexChange}>
      <SelectTrigger
        className="h-full border-0 shadow-none bg-transparent gap-1.5 px-3 shrink-0 rounded-none focus-visible:ring-0 w-auto min-w-0 *:data-[slot=select-value]:hidden"
        title={selected ? `${selected.name} (${selected.docsCount.toLocaleString()} docs)` : "Select index"}
      >
        <Database className="h-4 w-4 shrink-0 text-muted-foreground" />
        {selected && (
          <span className={`h-2 w-2 rounded-full shrink-0 ${healthColor(selected.health)}`} />
        )}
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {indices.map((idx) => (
          <SelectItem key={idx.name} value={idx.name}>
            <span className="flex items-center gap-2">
              <span className={`h-2 w-2 rounded-full shrink-0 ${healthColor(idx.health)}`} />
              <span>{idx.name}</span>
              <span className="text-muted-foreground text-xs">
                {idx.docsCount.toLocaleString()} docs
              </span>
            </span>
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}
