"use client";

import { Input } from "@/components/ui/input";
import type { FilterConfig } from "@/types/bi";

interface DateFilterProps {
  filter: FilterConfig;
  value: unknown;
  onChange: (value: unknown) => void;
}

interface DateRangeValue {
  start?: string;
  end?: string;
}

export function DateFilter({ filter, value, onChange }: DateFilterProps) {
  // Parse value as date range object or single date string
  let dateValue: DateRangeValue;
  if (typeof value === "string") {
    dateValue = { start: value, end: value };
  } else if (typeof value === "object" && value !== null) {
    dateValue = value as DateRangeValue;
  } else {
    dateValue = {};
  }

  const handleStartChange = (startVal: string) => {
    const newValue: DateRangeValue = { ...dateValue, start: startVal || undefined };
    // If both are undefined, set to null
    if (!newValue.start && !newValue.end) {
      onChange(null);
    } else {
      onChange(newValue);
    }
  };

  const handleEndChange = (endVal: string) => {
    const newValue: DateRangeValue = { ...dateValue, end: endVal || undefined };
    // If both are undefined, set to null
    if (!newValue.start && !newValue.end) {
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
          type="date"
          className="h-8 text-sm"
          value={dateValue.start ?? ""}
          onChange={(e) => handleStartChange(e.target.value)}
        />
        <span className="text-muted-foreground text-sm">to</span>
        <Input
          type="date"
          className="h-8 text-sm"
          value={dateValue.end ?? ""}
          onChange={(e) => handleEndChange(e.target.value)}
        />
      </div>
    </div>
  );
}
