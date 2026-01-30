"use client";

import { useEffect, useState } from "react";
import { Loader2 } from "lucide-react";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { getFilterOptions } from "@/lib/bi-api";
import type { FilterConfig } from "@/types/bi";

interface SelectFilterProps {
  filter: FilterConfig;
  value: unknown;
  onChange: (value: unknown) => void;
  dashboardId: string;
  dataSource?: Record<string, unknown>;
}

export function SelectFilter({
  filter,
  value,
  onChange,
  dashboardId,
  dataSource,
}: SelectFilterProps) {
  const [options, setOptions] = useState<unknown[]>(filter.options || []);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Fetch dynamic options if not provided statically
  useEffect(() => {
    if (filter.options && filter.options.length > 0) {
      setOptions(filter.options);
      return;
    }

    async function fetchOptions() {
      setIsLoading(true);
      setError(null);
      const result = await getFilterOptions(dashboardId, filter.field, dataSource);
      if (result.data) {
        setOptions(result.data.options);
      } else if (result.error) {
        console.error(`Failed to load options for ${filter.field}:`, result.error);
        setError("Failed to load options");
      }
      setIsLoading(false);
    }

    fetchOptions();
  }, [dashboardId, filter.field, filter.options, dataSource]);

  const displayValue = value !== null && value !== undefined ? String(value) : "";

  return (
    <div className="flex flex-col gap-1">
      <label className="text-xs text-muted-foreground font-medium">
        {filter.label || filter.field}
      </label>
      <Select
        value={displayValue}
        onValueChange={(v) => onChange(v === "__all__" ? null : v)}
        disabled={isLoading}
      >
        <SelectTrigger className="h-8 text-sm">
          {isLoading ? (
            <Loader2 className="h-3 w-3 animate-spin" />
          ) : error ? (
            <span className="text-destructive text-xs">Error</span>
          ) : (
            <SelectValue placeholder="All" />
          )}
        </SelectTrigger>
        <SelectContent>
          <SelectItem value="__all__">All</SelectItem>
          {options.map((opt) => (
            <SelectItem key={String(opt)} value={String(opt)}>
              {String(opt)}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  );
}
