"use client";

import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

interface DateRangeFilterProps {
  value: { from?: string; to?: string };
  onChange: (value: { from?: string; to?: string }) => void;
  bounds?: { minDate: string; maxDate: string };
}

export function DateRangeFilter({ value, onChange, bounds }: DateRangeFilterProps) {
  return (
    <div className="space-y-2">
      {bounds && (
        <p className="text-xs text-muted-foreground">
          Range: {bounds.minDate} to {bounds.maxDate}
        </p>
      )}
      <div className="flex items-center gap-2">
        <div className="flex-1">
          <Label className="text-xs text-muted-foreground">From</Label>
          <Input
            type="date"
            value={value.from ?? ""}
            min={bounds?.minDate}
            max={bounds?.maxDate}
            onChange={(e) => onChange({ ...value, from: e.target.value || undefined })}
            className="h-7 text-sm"
          />
        </div>
        <span className="text-muted-foreground mt-4">-</span>
        <div className="flex-1">
          <Label className="text-xs text-muted-foreground">To</Label>
          <Input
            type="date"
            value={value.to ?? ""}
            min={bounds?.minDate}
            max={bounds?.maxDate}
            onChange={(e) => onChange({ ...value, to: e.target.value || undefined })}
            className="h-7 text-sm"
          />
        </div>
      </div>
    </div>
  );
}
