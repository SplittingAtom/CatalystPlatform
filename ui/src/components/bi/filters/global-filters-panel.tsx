"use client";

import { useState, useEffect } from "react";
import { Filter, RotateCcw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { FilterControl } from "./filter-control";
import type { FilterConfig } from "@/types/bi";

interface GlobalFiltersPanelProps {
  filters: FilterConfig[];
  values: Record<string, unknown>;
  onChange: (values: Record<string, unknown>) => void;
  onApply: () => void;
}

export function GlobalFiltersPanel({
  filters,
  values,
  onChange,
  onApply,
}: GlobalFiltersPanelProps) {
  const [localValues, setLocalValues] = useState<Record<string, unknown>>(values);

  // Sync with external values
  useEffect(() => {
    setLocalValues(values);
  }, [values]);

  const handleFilterChange = (filterId: string, value: unknown) => {
    const newValues = { ...localValues, [filterId]: value };
    setLocalValues(newValues);
    onChange(newValues);
  };

  const handleReset = () => {
    const resetValues: Record<string, unknown> = {};
    filters.forEach((filter) => {
      resetValues[filter.id] = filter.default_value ?? null;
    });
    setLocalValues(resetValues);
    onChange(resetValues);
  };

  if (filters.length === 0) {
    return null;
  }

  return (
    <div className="border rounded-lg p-3 bg-muted/30">
      <div className="flex items-center justify-between mb-3">
        <div className="flex items-center gap-2 text-sm font-medium">
          <Filter className="h-4 w-4" />
          Filters
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant="ghost"
            size="sm"
            onClick={handleReset}
            className="h-7 text-xs"
          >
            <RotateCcw className="h-3 w-3 mr-1" />
            Reset
          </Button>
          <Button
            variant="default"
            size="sm"
            onClick={onApply}
            className="h-7 text-xs"
          >
            Apply
          </Button>
        </div>
      </div>

      <div className="grid grid-cols-2 md:grid-cols-4 lg:grid-cols-6 gap-3">
        {filters.map((filter) => (
          <FilterControl
            key={filter.id}
            filter={filter}
            value={localValues[filter.id]}
            onChange={(value) => handleFilterChange(filter.id, value)}
          />
        ))}
      </div>
    </div>
  );
}
