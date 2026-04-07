"use client";

import { useCallback, useMemo, useState, useEffect } from "react";
import {
  DndContext,
  closestCenter,
  KeyboardSensor,
  PointerSensor,
  useSensor,
  useSensors,
  type DragEndEvent,
} from "@dnd-kit/core";
import {
  SortableContext,
  sortableKeyboardCoordinates,
  useSortable,
  verticalListSortingStrategy,
} from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { X, ChevronDown, GripVertical } from "lucide-react";
import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  Collapsible,
  CollapsibleTrigger,
  CollapsibleContent,
} from "@/components/ui/collapsible";
import { Badge } from "@/components/ui/badge";
import { CheckboxListFilter } from "@/components/filters/checkbox-list-filter";
import { SearchableListFilter } from "@/components/filters/searchable-list-filter";
import { NumericRangeFilter } from "@/components/filters/numeric-range-filter";
import { DateRangeFilter } from "@/components/filters/date-range-filter";
import { BooleanToggleFilter } from "@/components/filters/boolean-toggle-filter";
import {
  FilterConfig,
  FacetResults,
  ActiveFilters,
  FilterValue,
  hasActiveFilters,
} from "@/lib/filter-types";
const STORAGE_KEY = "rup-filter-order";

function loadOrder(): string[] | null {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

function saveOrder(fields: string[]) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(fields));
  } catch {
    // storage full or unavailable — ignore
  }
}

function applyOrder(filters: FilterConfig[], order: string[] | null): FilterConfig[] {
  if (!order || order.length === 0) return filters;
  const byField = new Map(filters.map((f) => [f.field, f]));
  const ordered: FilterConfig[] = [];
  for (const field of order) {
    const config = byField.get(field);
    if (config) {
      ordered.push(config);
      byField.delete(field);
    }
  }
  // Append any new filters not in saved order
  for (const config of byField.values()) {
    ordered.push(config);
  }
  return ordered;
}

// ---------------------------------------------------------------------------
// Sortable filter item
// ---------------------------------------------------------------------------

interface SortableFilterItemProps {
  config: FilterConfig;
  isActive: boolean;
  activeLabel: string;
  children: React.ReactNode;
}

function SortableFilterItem({
  config,
  isActive,
  activeLabel,
  children,
}: SortableFilterItemProps) {
  const {
    attributes,
    listeners,
    setNodeRef,
    transform,
    transition,
    isDragging,
  } = useSortable({ id: config.field });

  const style = {
    transform: CSS.Transform.toString(transform),
    transition,
    opacity: isDragging ? 0.5 : undefined,
    zIndex: isDragging ? 10 : undefined,
    position: "relative" as const,
  };

  return (
    <div ref={setNodeRef} style={style}>
      <Collapsible defaultOpen={isActive}>
        <div className="rounded-lg border bg-card shadow-sm overflow-hidden">
          <div className="flex items-center hover:bg-accent/50 transition-colors">
            <button
              type="button"
              className="flex h-full shrink-0 cursor-grab items-center px-1.5 text-muted-foreground/50 hover:text-muted-foreground active:cursor-grabbing"
              {...attributes}
              {...listeners}
            >
              <GripVertical className="h-3.5 w-3.5" />
            </button>
            <CollapsibleTrigger className="flex flex-1 min-w-0 items-center justify-between py-2 pr-3 text-sm font-medium [&[data-state=open]>svg]:rotate-180">
              <span className="flex items-center gap-2 truncate">
                {config.label}
                {isActive && (
                  <Badge
                    variant="secondary"
                    className="h-4 min-w-4 px-1 text-[10px] leading-none"
                  >
                    {activeLabel}
                  </Badge>
                )}
              </span>
              <ChevronDown className="h-4 w-4 shrink-0 text-muted-foreground transition-transform duration-200" />
            </CollapsibleTrigger>
          </div>
          <CollapsibleContent className="px-3 pb-3">
            {children}
          </CollapsibleContent>
        </div>
      </Collapsible>
    </div>
  );
}

// ---------------------------------------------------------------------------
// FilterPane
// ---------------------------------------------------------------------------

interface FilterPaneProps {
  filters: FilterConfig[];
  facets: FacetResults;
  activeFilters: ActiveFilters;
  onFilterChange: (field: string, value: FilterValue | undefined) => void;
  onClearAll: () => void;
}

export function FilterPane({
  filters,
  facets,
  activeFilters,
  onFilterChange,
  onClearAll,
}: FilterPaneProps) {
  const [order, setOrder] = useState<string[] | null>(() => loadOrder());

  const orderedFilters = useMemo(
    () => applyOrder(filters, order),
    [filters, order]
  );

  // Persist order changes
  useEffect(() => {
    if (order) saveOrder(order);
  }, [order]);

  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 5 } }),
    useSensor(KeyboardSensor, {
      coordinateGetter: sortableKeyboardCoordinates,
    })
  );

  const handleDragEnd = useCallback(
    (event: DragEndEvent) => {
      const { active, over } = event;
      if (!over || active.id === over.id) return;

      const fields = orderedFilters.map((f) => f.field);
      const oldIndex = fields.indexOf(active.id as string);
      const newIndex = fields.indexOf(over.id as string);
      if (oldIndex === -1 || newIndex === -1) return;

      const next = [...fields];
      next.splice(oldIndex, 1);
      next.splice(newIndex, 0, active.id as string);
      setOrder(next);
    },
    [orderedFilters]
  );

  const renderFilter = useCallback(
    (config: FilterConfig) => {
      const facetValues = facets[config.field];

      switch (config.type) {
        case "checkbox-list":
          return (
            <CheckboxListFilter
              facets={facetValues ?? []}
              selected={(activeFilters[config.field] as string[]) ?? []}
              onChange={(selected) =>
                onFilterChange(config.field, selected.length > 0 ? selected : undefined)
              }
            />
          );

        case "searchable-list":
          return (
            <SearchableListFilter
              facets={facetValues ?? []}
              selected={(activeFilters[config.field] as string[]) ?? []}
              onChange={(selected) =>
                onFilterChange(config.field, selected.length > 0 ? selected : undefined)
              }
            />
          );

        case "numeric-range":
          return (
            <NumericRangeFilter
              value={(activeFilters[config.field] as { min?: number; max?: number }) ?? {}}
              onChange={(val) => {
                const hasValue = val.min !== undefined || val.max !== undefined;
                onFilterChange(config.field, hasValue ? val : undefined);
              }}
              bounds={config.bounds && "min" in config.bounds ? config.bounds : undefined}
            />
          );

        case "date-range":
          return (
            <DateRangeFilter
              value={(activeFilters[config.field] as { from?: string; to?: string }) ?? {}}
              onChange={(val) => {
                const hasValue = val.from !== undefined || val.to !== undefined;
                onFilterChange(config.field, hasValue ? val : undefined);
              }}
              bounds={config.bounds && "minDate" in config.bounds ? config.bounds : undefined}
            />
          );

        case "boolean-toggle":
          return (
            <BooleanToggleFilter
              field={config.field}
              value={activeFilters[config.field] as boolean | undefined}
              onChange={(val) => onFilterChange(config.field, val)}
            />
          );
      }
    },
    [facets, activeFilters, onFilterChange]
  );

  const isActive = (field: string): boolean => {
    const val = activeFilters[field];
    if (val === undefined || val === null) return false;
    if (Array.isArray(val)) return val.length > 0;
    if (typeof val === "boolean") return true;
    if (typeof val === "object") {
      return Object.values(val).some((v) => v !== undefined);
    }
    return false;
  };

  const activeLabel = (field: string): string => {
    const val = activeFilters[field];
    if (Array.isArray(val)) return String(val.length);
    return "1";
  };

  if (filters.length === 0) {
    return (
      <p className="text-sm text-muted-foreground py-2">
        No filterable fields available.
      </p>
    );
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3">
      {hasActiveFilters(activeFilters) && (
        <div className="flex shrink-0 items-center justify-between">
          <span className="text-xs text-muted-foreground">Active filters</span>
          <Button
            variant="ghost"
            size="sm"
            className="h-6 text-xs px-2"
            onClick={onClearAll}
          >
            <X className="h-3 w-3 mr-1" />
            Clear all
          </Button>
        </div>
      )}

      <ScrollArea className="min-h-0 flex-1">
        <DndContext
          sensors={sensors}
          collisionDetection={closestCenter}
          onDragEnd={handleDragEnd}
        >
          <SortableContext
            items={orderedFilters.map((f) => f.field)}
            strategy={verticalListSortingStrategy}
          >
            <div className="space-y-2 pr-2">
              {orderedFilters.map((config) => (
                <SortableFilterItem
                  key={config.field}
                  config={config}
                  isActive={isActive(config.field)}
                  activeLabel={activeLabel(config.field)}
                >
                  {renderFilter(config)}
                </SortableFilterItem>
              ))}
            </div>
          </SortableContext>
        </DndContext>
      </ScrollArea>
    </div>
  );
}
