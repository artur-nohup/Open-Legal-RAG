"use client";

import { useEffect, useState } from "react";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Button } from "@/components/ui/button";
import { X } from "lucide-react";
import type { FilterOptions } from "@/lib/types";
import { PIPELINE_STATUSES } from "@/lib/types";

interface ToolbarProps {
  search: string;
  onSearchChange: (value: string) => void;
  pipelineStatus: string;
  onPipelineStatusChange: (value: string) => void;
  extension: string;
  onExtensionChange: (value: string) => void;
}

export function Toolbar({
  search,
  onSearchChange,
  pipelineStatus,
  onPipelineStatusChange,
  extension,
  onExtensionChange,
}: ToolbarProps) {
  const [filters, setFilters] = useState<FilterOptions | null>(null);

  useEffect(() => {
    fetch("/api/filters")
      .then((r) => r.json())
      .then((data) => {
        if (data && Array.isArray(data.extensions)) setFilters(data);
      })
      .catch(console.error);
  }, []);

  const hasFilters =
    search ||
    pipelineStatus !== "all" ||
    extension !== "all";

  const clearFilters = () => {
    onSearchChange("");
    onPipelineStatusChange("all");
    onExtensionChange("all");
  };

  return (
    <div className="flex flex-wrap items-center gap-2">
      <Input
        placeholder="Search filename, title, dossier..."
        value={search}
        onChange={(e) => onSearchChange(e.target.value)}
        className="w-[250px]"
      />

      <Select
        value={pipelineStatus}
        onValueChange={onPipelineStatusChange}
      >
        <SelectTrigger className="w-[140px]">
          <SelectValue placeholder="Status" />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value="all">All statuses</SelectItem>
          {PIPELINE_STATUSES.map((s) => (
            <SelectItem key={s} value={s}>
              {s}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>

      <Select value={extension} onValueChange={onExtensionChange}>
        <SelectTrigger className="w-[130px]">
          <SelectValue placeholder="Extension" />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value="all">All extensions</SelectItem>
          {filters?.extensions.map((e) => (
            <SelectItem key={e} value={e}>
              {e}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>

      {hasFilters && (
        <Button variant="ghost" size="sm" onClick={clearFilters}>
          <X className="mr-1 h-4 w-4" />
          Clear
        </Button>
      )}
    </div>
  );
}
