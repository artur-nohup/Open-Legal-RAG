"use client";

import { useState, useMemo } from "react";
import { Search } from "lucide-react";
import { Input } from "@/components/ui/input";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import { ScrollArea } from "@/components/ui/scroll-area";
import { FacetValue } from "@/lib/filter-types";

interface SearchableListFilterProps {
  facets: FacetValue[];
  selected: string[];
  onChange: (selected: string[]) => void;
}

export function SearchableListFilter({
  facets,
  selected,
  onChange,
}: SearchableListFilterProps) {
  const [search, setSearch] = useState("");

  const filtered = useMemo(() => {
    if (!search.trim()) return facets;
    const lower = search.toLowerCase();
    return facets.filter((f) => {
      const label = (f.label ?? f.value).toLowerCase();
      return label.includes(lower) || f.value.toLowerCase().includes(lower);
    });
  }, [facets, search]);

  const toggle = (value: string) => {
    if (selected.includes(value)) {
      onChange(selected.filter((v) => v !== value));
    } else {
      onChange([...selected, value]);
    }
  };

  return (
    <div className="space-y-2">
      <div className="relative">
        <Search className="absolute left-2 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-muted-foreground" />
        <Input
          type="text"
          placeholder="Search..."
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          className="h-8 pl-7 text-sm"
        />
      </div>
      <ScrollArea className="max-h-48">
        <div className="space-y-1.5 pr-2">
          {filtered.length === 0 ? (
            <p className="text-xs text-muted-foreground italic">
              No matching values
            </p>
          ) : (
            filtered.map((facet) => (
              <div key={facet.value} className="flex items-center gap-2">
                <Checkbox
                  id={`sfacet-${facet.value}`}
                  checked={selected.includes(facet.value)}
                  onCheckedChange={() => toggle(facet.value)}
                />
                <Label
                  htmlFor={`sfacet-${facet.value}`}
                  className="flex-1 text-sm font-normal cursor-pointer leading-tight truncate"
                >
                  {facet.label ?? facet.value}
                </Label>
                <span className="text-xs text-muted-foreground tabular-nums shrink-0">
                  {facet.count}
                </span>
              </div>
            ))
          )}
        </div>
      </ScrollArea>
    </div>
  );
}
