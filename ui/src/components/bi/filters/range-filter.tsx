"use client";

import { Input } from "@/components/ui/input";
import type { FilterConfig } from "@/types/bi";

interface RangeFilterProps {
  filter: FilterConfig;
  value: unknown;
  onChange: (value: unknown) => void;
}

interface RangeValue {
  min?: number;
  max?: number;
}

export function RangeFilter({ filter, value, onChange }: RangeFilterProps) {
  // Parse value as range object
  const rangeValue: RangeValue = typeof value === "object" && value !== null
    ? (value as RangeValue)
    : {};

  const handleMinChange = (minVal: string) => {
    const min = minVal === "" ? undefined : Number(minVal);
    const newValue = { ...rangeValue, min };
    // If both are undefined, set to null
    if (newValue.min === undefined && newValue.max === undefined) {
      onChange(null);
    } else {
      onChange(newValue);
    }
  };

  const handleMaxChange = (maxVal: string) => {
    const max = maxVal === "" ? undefined : Number(maxVal);
    const newValue = { ...rangeValue, max };
    // If both are undefined, set to null
    if (newValue.min === undefined && newValue.max === undefined) {
      onChange(null);
    } else {
      onChange(newValue);
    }
  };

  return (
    <div className="flex flex-col gap-1">
      <label className="text-xs text-muted-foreground font-medium">
        {filter.label || filter.field}
      </label>
      <div className="flex items-center gap-2">
        <Input
          type="number"
          placeholder="Min"
          className="h-8 text-sm"
          value={rangeValue.min ?? ""}
          onChange={(e) => handleMinChange(e.target.value)}
        />
        <span className="text-muted-foreground text-sm">-</span>
        <Input
          type="number"
          placeholder="Max"
          className="h-8 text-sm"
          value={rangeValue.max ?? ""}
          onChange={(e) => handleMaxChange(e.target.value)}
        />
      </div>
    </div>
  );
}
