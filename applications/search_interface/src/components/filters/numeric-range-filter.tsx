"use client";

import { useState, useEffect, useCallback } from "react";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Slider } from "@/components/ui/slider";

interface NumericRangeFilterProps {
  value: { min?: number; max?: number };
  onChange: (value: { min?: number; max?: number }) => void;
  bounds?: { min: number; max: number };
}

export function NumericRangeFilter({
  value,
  onChange,
  bounds: propBounds,
}: NumericRangeFilterProps) {
  const bounds = propBounds ?? { min: 0, max: 100 };

  const [localMin, setLocalMin] = useState<string>(
    value.min !== undefined ? String(value.min) : ""
  );
  const [localMax, setLocalMax] = useState<string>(
    value.max !== undefined ? String(value.max) : ""
  );

  useEffect(() => {
    setLocalMin(value.min !== undefined ? String(value.min) : "");
    setLocalMax(value.max !== undefined ? String(value.max) : "");
  }, [value.min, value.max]);

  const commit = useCallback(() => {
    const min = localMin.trim() ? Number(localMin) : undefined;
    const max = localMax.trim() ? Number(localMax) : undefined;
    if ((min === undefined || !isNaN(min)) && (max === undefined || !isNaN(max))) {
      onChange({ min, max });
    }
  }, [localMin, localMax, onChange]);

  const handleSliderChange = useCallback(
    (values: number[]) => {
      const [min, max] = values;
      onChange({
        min: min === bounds.min ? undefined : min,
        max: max === bounds.max ? undefined : max,
      });
    },
    [bounds.min, bounds.max, onChange]
  );

  if (bounds.min === bounds.max) {
    return (
      <p className="text-xs text-muted-foreground italic">
        All values: {bounds.min}
      </p>
    );
  }

  const sliderMin = value.min ?? bounds.min;
  const sliderMax = value.max ?? bounds.max;

  return (
    <div className="space-y-3">
      <Slider
        min={bounds.min}
        max={bounds.max}
        step={1}
        value={[sliderMin, sliderMax]}
        onValueChange={handleSliderChange}
        className="py-1"
      />
      <div className="flex items-center gap-2">
        <div className="flex-1">
          <Label className="text-xs text-muted-foreground">Min</Label>
          <Input
            type="number"
            value={localMin}
            placeholder={String(bounds.min)}
            onChange={(e) => setLocalMin(e.target.value)}
            onBlur={commit}
            onKeyDown={(e) => e.key === "Enter" && commit()}
            className="h-7 text-sm"
          />
        </div>
        <span className="text-muted-foreground mt-4">-</span>
        <div className="flex-1">
          <Label className="text-xs text-muted-foreground">Max</Label>
          <Input
            type="number"
            value={localMax}
            placeholder={String(bounds.max)}
            onChange={(e) => setLocalMax(e.target.value)}
            onBlur={commit}
            onKeyDown={(e) => e.key === "Enter" && commit()}
            className="h-7 text-sm"
          />
        </div>
      </div>
    </div>
  );
}
