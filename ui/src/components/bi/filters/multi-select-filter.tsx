"use client";

import { useEffect, useState } from "react";
import { Check, ChevronsUpDown, Loader2, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import { getFilterOptions } from "@/lib/bi-api";
import type { FilterConfig } from "@/types/bi";

interface MultiSelectFilterProps {
  filter: FilterConfig;
  value: unknown;
  onChange: (value: unknown) => void;
  dashboardId: string;
  dataSource?: Record<string, unknown>;
}

export function MultiSelectFilter({
  filter,
  value,
  onChange,
  dashboardId,
  dataSource,
}: MultiSelectFilterProps) {
  const [options, setOptions] = useState<unknown[]>(filter.options || []);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState(false);

  // Normalize value to array
  const selectedValues: unknown[] = Array.isArray(value) ? value : value ? [value] : [];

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

  const toggleOption = (opt: unknown) => {
    const strOpt = String(opt);
    const newValues = selectedValues.map(String).includes(strOpt)
      ? selectedValues.filter((v) => String(v) !== strOpt)
      : [...selectedValues, opt];
    onChange(newValues.length > 0 ? newValues : null);
  };

  const clearAll = () => {
    onChange(null);
  };

  return (
    <div className="flex flex-col gap-1">
      <label className="text-xs text-muted-foreground font-medium">
        {filter.label || filter.field}
      </label>
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger asChild>
          <Button
            variant="outline"
            role="combobox"
            aria-expanded={open}
            className="h-8 justify-between text-sm font-normal"
            disabled={isLoading}
          >
            {isLoading ? (
              <Loader2 className="h-3 w-3 animate-spin" />
            ) : error ? (
              <span className="text-destructive text-xs">Error</span>
            ) : selectedValues.length > 0 ? (
              <span className="truncate">
                {selectedValues.length} selected
              </span>
            ) : (
              <span className="text-muted-foreground">All</span>
            )}
            <ChevronsUpDown className="ml-2 h-3 w-3 shrink-0 opacity-50" />
          </Button>
        </PopoverTrigger>
        <PopoverContent className="w-[200px] p-0" align="start">
          <div className="max-h-[300px] overflow-auto">
            {options.map((opt) => {
              const strOpt = String(opt);
              const isSelected = selectedValues.map(String).includes(strOpt);
              return (
                <div
                  key={strOpt}
                  className={cn(
                    "flex items-center gap-2 px-3 py-2 cursor-pointer hover:bg-accent text-sm",
                    isSelected && "bg-accent"
                  )}
                  onClick={() => toggleOption(opt)}
                >
                  <div
                    className={cn(
                      "h-4 w-4 border rounded flex items-center justify-center",
                      isSelected ? "bg-primary border-primary" : "border-input"
                    )}
                  >
                    {isSelected && <Check className="h-3 w-3 text-primary-foreground" />}
                  </div>
                  <span className="truncate">{strOpt}</span>
                </div>
              );
            })}
          </div>
          {selectedValues.length > 0 && (
            <div className="border-t p-2">
              <Button
                variant="ghost"
                size="sm"
                className="w-full h-7 text-xs"
                onClick={clearAll}
              >
                Clear all
              </Button>
            </div>
          )}
        </PopoverContent>
      </Popover>
      {/* Show selected badges below */}
      {selectedValues.length > 0 && selectedValues.length <= 3 && (
        <div className="flex flex-wrap gap-1 mt-1">
          {selectedValues.map((v) => (
            <Badge
              key={String(v)}
              variant="secondary"
              className="text-xs h-5 px-1.5 gap-1"
            >
              {String(v)}
              <X
                className="h-3 w-3 cursor-pointer"
                onClick={() => toggleOption(v)}
              />
            </Badge>
          ))}
        </div>
      )}
    </div>
  );
}
