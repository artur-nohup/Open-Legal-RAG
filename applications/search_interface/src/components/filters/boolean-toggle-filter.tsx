"use client";

import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

interface BooleanToggleFilterProps {
  field: string;
  value: boolean | undefined;
  onChange: (value: boolean | undefined) => void;
}

export function BooleanToggleFilter({
  field,
  value,
  onChange,
}: BooleanToggleFilterProps) {
  const selectValue =
    value === true ? "yes" : value === false ? "no" : "any";

  return (
    <Select
      value={selectValue}
      onValueChange={(v) => {
        if (v === "yes") onChange(true);
        else if (v === "no") onChange(false);
        else onChange(undefined);
      }}
    >
      <SelectTrigger size="sm" className="w-full">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value="any">Any</SelectItem>
        <SelectItem value="yes">Yes</SelectItem>
        <SelectItem value="no">No</SelectItem>
      </SelectContent>
    </Select>
  );
}
