import type { FacetValue } from "@/lib/types";
export type { FacetValue };

/** Facet results keyed by field name */
export type FacetResults = Record<string, FacetValue[]>;

/** What kind of filter UI to render */
export type FilterComponentType =
  | "checkbox-list"
  | "searchable-list"
  | "numeric-range"
  | "date-range"
  | "boolean-toggle";

/** Resolved filter config for a single field */
export interface FilterConfig {
  field: string;
  label: string;
  type: FilterComponentType;
  bounds?: { min: number; max: number } | { minDate: string; maxDate: string };
}

/** Active filter value — varies by filter type */
export type FilterValue =
  | string[]
  | { min?: number; max?: number }
  | { from?: string; to?: string }
  | boolean;

/** All active filters keyed by field name */
export type ActiveFilters = Record<string, FilterValue>;

/** Check if any filters are active */
export function hasActiveFilters(filters: ActiveFilters): boolean {
  for (const value of Object.values(filters)) {
    if (value === undefined || value === null) continue;
    if (Array.isArray(value) && value.length > 0) return true;
    if (typeof value === "boolean") return true;
    if (typeof value === "object" && !Array.isArray(value)) {
      const obj = value as Record<string, unknown>;
      if (Object.values(obj).some((v) => v !== undefined)) return true;
    }
  }
  return false;
}

/** Count how many filters are active */
export function countActiveFilters(filters: ActiveFilters): number {
  let count = 0;
  for (const value of Object.values(filters)) {
    if (value === undefined || value === null) continue;
    if (Array.isArray(value) && value.length > 0) count++;
    else if (typeof value === "boolean") count++;
    else if (typeof value === "object" && !Array.isArray(value)) {
      const obj = value as Record<string, unknown>;
      if (Object.values(obj).some((v) => v !== undefined)) count++;
    }
  }
  return count;
}
