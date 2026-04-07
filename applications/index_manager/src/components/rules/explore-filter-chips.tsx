"use client";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { X } from "lucide-react";

interface FilterCondition {
  field: string;
  sql: string;
}

interface ExploreFilterChipsProps {
  filters: FilterCondition[];
  onRemove: (index: number) => void;
  onClear: () => void;
}

export function ExploreFilterChips({
  filters,
  onRemove,
  onClear,
}: ExploreFilterChipsProps) {
  if (filters.length === 0) return null;

  return (
    <div className="flex flex-wrap items-center gap-1 border-b px-3 py-1.5">
      {filters.map((filter, i) => (
        <Badge
          key={i}
          variant="secondary"
          className="text-[10px] font-normal py-0 pl-1.5 pr-0.5 gap-0.5 h-5"
        >
          <span className="font-mono max-w-[200px] truncate">{filter.sql}</span>
          <button
            className="ml-0.5 rounded-sm hover:bg-muted p-0.5"
            onClick={() => onRemove(i)}
          >
            <X className="h-2.5 w-2.5" />
          </button>
        </Badge>
      ))}
      <Button
        variant="ghost"
        size="sm"
        className="h-5 px-1.5 text-[10px]"
        onClick={onClear}
      >
        Clear all
      </Button>
    </div>
  );
}
