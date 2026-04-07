"use client";

import { forwardRef, useRef, useEffect, useCallback } from "react";
import { Search, SlidersHorizontal } from "lucide-react";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { FilterPane } from "@/components/filter-pane";
import { IndexSelector, type IndexInfo } from "@/components/index-selector";
import {
  FilterConfig,
  FacetResults,
  ActiveFilters,
  FilterValue,
  countActiveFilters,
} from "@/lib/filter-types";

interface SearchBarProps {
  query: string;
  onQueryChange: (query: string) => void;
  onSearch: () => void;
  resultCount: number;
  totalCount?: number;
  filters: FilterConfig[];
  facets: FacetResults;
  activeFilters: ActiveFilters;
  onFilterChange: (field: string, value: FilterValue | undefined) => void;
  onClearFilters: () => void;
  filtersOpen: boolean;
  onFiltersOpenChange: (open: boolean) => void;
  indices: IndexInfo[];
  selectedIndex: string | null;
  onIndexChange: (name: string) => void;
  indicesLoading?: boolean;
}

export const SearchBar = forwardRef<HTMLInputElement, SearchBarProps>(function SearchBar({
  query,
  onQueryChange,
  onSearch,
  resultCount,
  totalCount,
  filters,
  facets,
  activeFilters,
  onFilterChange,
  onClearFilters,
  filtersOpen,
  onFiltersOpenChange,
  indices,
  selectedIndex,
  onIndexChange,
  indicesLoading,
}, ref) {
  const activeFilterCount = countActiveFilters(activeFilters);
  const panelRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);

  const handleClickOutside = useCallback(
    (event: MouseEvent) => {
      if (!filtersOpen) return;
      const target = event.target as Node;
      if (
        panelRef.current &&
        !panelRef.current.contains(target) &&
        buttonRef.current &&
        !buttonRef.current.contains(target)
      ) {
        onFiltersOpenChange(false);
      }
    },
    [filtersOpen, onFiltersOpenChange]
  );

  const handleKeyDown = useCallback(
    (event: KeyboardEvent) => {
      if (event.key === "Escape" && filtersOpen) {
        onFiltersOpenChange(false);
      }
    },
    [filtersOpen, onFiltersOpenChange]
  );

  useEffect(() => {
    document.addEventListener("mousedown", handleClickOutside);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handleClickOutside);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [handleClickOutside, handleKeyDown]);

  return (
    <div className="w-full relative">
      {/* Single unified bar: [Index | Search | Filters] */}
      <div className="flex items-center h-11 rounded-lg border bg-background shadow-sm overflow-visible">
        {/* Index selector */}
        <IndexSelector
          indices={indices}
          selectedIndex={selectedIndex}
          onIndexChange={onIndexChange}
          loading={indicesLoading}
        />

        {/* Divider */}
        <div className="w-px h-5 bg-border shrink-0" />

        {/* Search input */}
        <div className="relative flex-1 min-w-0">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" />
          <Input
            ref={ref}
            type="text"
            placeholder="Search documents..."
            value={query}
            onChange={(e) => onQueryChange(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") onSearch();
            }}
            className="h-full border-0 shadow-none rounded-none pl-9 text-sm focus-visible:ring-0"
          />
        </div>

        {/* Divider */}
        <div className="w-px h-5 bg-border shrink-0" />

        {/* Filter button */}
        <button
          ref={buttonRef}
          type="button"
          className="flex items-center gap-1.5 px-3 h-full shrink-0 text-sm text-muted-foreground hover:text-foreground transition-colors"
          onClick={() => onFiltersOpenChange(!filtersOpen)}
          aria-expanded={filtersOpen}
          aria-haspopup="true"
        >
          <SlidersHorizontal className="h-4 w-4" />
          <span>Filters</span>
          {activeFilterCount > 0 && (
            <Badge
              variant="secondary"
              className="h-4 min-w-4 px-1 text-[10px] leading-none"
            >
              {activeFilterCount}
            </Badge>
          )}
        </button>
      </div>

      {/* Result count — shown below the bar */}
      {query.trim() && (
        <p className="text-xs text-muted-foreground mt-1.5 px-1">
          {resultCount} result{resultCount !== 1 ? "s" : ""} found
          {totalCount !== undefined && totalCount !== resultCount && (
            <span> of {totalCount} total</span>
          )}
        </p>
      )}

      {/* Filter overlay panel */}
      {filtersOpen && (
        <div
          ref={panelRef}
          className="absolute right-0 top-full mt-1 z-50 w-full max-w-2xl h-[min(24rem,calc(100vh-12rem))] rounded-lg border bg-muted p-3 shadow-lg flex flex-col overflow-hidden"
        >
          <FilterPane
            filters={filters}
            facets={facets}
            activeFilters={activeFilters}
            onFilterChange={onFilterChange}
            onClearAll={onClearFilters}
          />
        </div>
      )}
    </div>
  );
});
