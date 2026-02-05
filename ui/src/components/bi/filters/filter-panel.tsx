"use client";

import { ChevronDown, ChevronUp, Filter, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { SelectFilter } from "./select-filter";
import { MultiSelectFilter } from "./multi-select-filter";
import { RangeFilter } from "./range-filter";
import { DateFilter } from "./date-filter";
import type { FilterConfig } from "@/types/bi";

interface FilterPanelProps {
  filters: FilterConfig[];
  filterValues: Record<string, unknown>;
  onFilterChange: (filterId: string, value: unknown) => void;
  onClearAll: () => void;
  isExpanded: boolean;
  onToggleExpanded: () => void;
  dashboardId: string;
  dataSource?: Record<string, unknown>;
}

export function FilterPanel({
  filters,
  filterValues,
  onFilterChange,
  onClearAll,
  isExpanded,
  onToggleExpanded,
  dashboardId,
  dataSource,
}: FilterPanelProps) {
  // Count active filters (non-null values)
  const activeFilterCount = Object.values(filterValues).filter(
    (v) => v !== null && v !== undefined
  ).length;

  // Don't render if no filters configured
  if (filters.length === 0) {
    return null;
  }

  return (
    <div className="border-b border-border bg-muted/30">
      {/* Header */}
      <div className="flex items-center justify-between px-4 py-2">
        <div className="flex items-center gap-2">
          <Filter className="h-4 w-4 text-muted-foreground" />
          <span className="text-sm font-medium">Filters</span>
          {activeFilterCount > 0 && (
            <span className="text-xs bg-primary text-primary-foreground px-1.5 py-0.5 rounded-full">
              {activeFilterCount}
            </span>
          )}
        </div>

        <div className="flex items-center gap-2">
          {activeFilterCount > 0 && (
            <Button
              variant="ghost"
              size="sm"
              className="h-7 text-xs"
              onClick={onClearAll}
            >
              <X className="h-3 w-3 mr-1" />
              Clear
            </Button>
          )}
          <Button
            variant="ghost"
            size="icon"
            className="h-7 w-7"
            onClick={onToggleExpanded}
            aria-label={isExpanded ? "Collapse filters" : "Expand filters"}
          >
            {isExpanded ? (
              <ChevronUp className="h-4 w-4" />
            ) : (
              <ChevronDown className="h-4 w-4" />
            )}
          </Button>
        </div>
      </div>

      {/* Filter Controls */}
      {isExpanded && (
        <div className="px-4 pb-3">
          <div className="flex flex-wrap gap-4">
            {filters.map((filter) => {
              const value = filterValues[filter.id];

              switch (filter.filter_type) {
                case "select":
                  return (
                    <div key={filter.id} className="min-w-[150px]">
                      <SelectFilter
                        filter={filter}
                        value={value}
                        onChange={(v) => onFilterChange(filter.id, v)}
                        dashboardId={dashboardId}
                        dataSource={dataSource}
                      />
                    </div>
                  );

                case "multi-select":
                  return (
                    <div key={filter.id} className="min-w-[150px]">
                      <MultiSelectFilter
                        filter={filter}
                        value={value}
                        onChange={(v) => onFilterChange(filter.id, v)}
                        dashboardId={dashboardId}
                        dataSource={dataSource}
                      />
                    </div>
                  );

                case "range":
                  return (
                    <div key={filter.id} className="min-w-[200px]">
                      <RangeFilter
                        filter={filter}
                        value={value}
                        onChange={(v) => onFilterChange(filter.id, v)}
                      />
                    </div>
                  );

                case "date":
                  return (
                    <div key={filter.id} className="min-w-[280px]">
                      <DateFilter
                        filter={filter}
                        value={value}
                        onChange={(v) => onFilterChange(filter.id, v)}
                      />
                    </div>
                  );

                default:
                  return null;
              }
            })}
          </div>
        </div>
      )}
    </div>
  );
}
