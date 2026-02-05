"use client";

import { useState, useEffect } from "react";
import { Loader2, Plus, Trash2, GripVertical } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { updateDashboard } from "@/lib/bi-api";
import type { Dashboard, FilterConfig, ChartSchemaResponse } from "@/types/bi";

interface FilterConfigDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  dashboard: Dashboard;
  chartSchemas: Record<string, ChartSchemaResponse>;
  onSaved: () => void;
}

// Generate unique ID
function generateId(): string {
  return `filter_${Date.now()}_${Math.random().toString(36).substring(2, 9)}`;
}

export function FilterConfigDialog({
  open,
  onOpenChange,
  dashboard,
  chartSchemas,
  onSaved,
}: FilterConfigDialogProps) {
  const [filters, setFilters] = useState<FilterConfig[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Collect all available columns from chart schemas
  const availableColumns: string[] = [];
  const columnSet = new Set<string>();
  Object.values(chartSchemas).forEach((schema) => {
    schema.schema.forEach((col) => {
      if (!columnSet.has(col.name)) {
        columnSet.add(col.name);
        availableColumns.push(col.name);
      }
    });
  });
  availableColumns.sort();

  // Reset form when dialog opens
  useEffect(() => {
    if (open) {
      setFilters([...dashboard.global_filters]);
      setError(null);
    }
  }, [open, dashboard.global_filters]);

  const addFilter = () => {
    const newFilter: FilterConfig = {
      id: generateId(),
      field: availableColumns[0] || "",
      label: "",
      filter_type: "select",
      default_value: null,
      options: [],
    };
    setFilters([...filters, newFilter]);
  };

  const removeFilter = (filterId: string) => {
    setFilters(filters.filter((f) => f.id !== filterId));
  };

  const updateFilter = (filterId: string, updates: Partial<FilterConfig>) => {
    setFilters(
      filters.map((f) => (f.id === filterId ? { ...f, ...updates } : f))
    );
  };

  const handleSave = async () => {
    // Validate filters
    for (const filter of filters) {
      if (!filter.field) {
        setError("All filters must have a field selected");
        return;
      }
    }

    setIsLoading(true);
    setError(null);

    const result = await updateDashboard(dashboard.id, {
      global_filters: filters,
    });

    setIsLoading(false);

    if (result.error) {
      setError(result.error);
    } else {
      onSaved();
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[600px] max-h-[80vh] overflow-hidden flex flex-col">
        <DialogHeader>
          <DialogTitle>Configure Global Filters</DialogTitle>
          <DialogDescription>
            Add filters that apply to all charts in this dashboard. Users can set
            filter values to dynamically update the dashboard data.
          </DialogDescription>
        </DialogHeader>

        <div className="flex-1 overflow-auto py-4">
          {filters.length === 0 ? (
            <div className="text-center py-8 text-muted-foreground">
              <p className="mb-4">No filters configured</p>
              <Button onClick={addFilter} variant="outline" size="sm">
                <Plus className="h-4 w-4 mr-2" />
                Add Filter
              </Button>
            </div>
          ) : (
            <div className="space-y-4">
              {filters.map((filter, index) => (
                <div
                  key={filter.id}
                  className="border rounded-lg p-4 space-y-3 bg-muted/20"
                >
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-2">
                      <GripVertical className="h-4 w-4 text-muted-foreground" />
                      <span className="text-sm font-medium">
                        Filter {index + 1}
                      </span>
                    </div>
                    <Button
                      variant="ghost"
                      size="icon"
                      className="h-7 w-7 text-destructive"
                      onClick={() => removeFilter(filter.id)}
                      aria-label="Remove filter"
                    >
                      <Trash2 className="h-4 w-4" />
                    </Button>
                  </div>

                  <div className="grid grid-cols-2 gap-3">
                    <div className="space-y-1">
                      <Label className="text-xs">Field</Label>
                      <Select
                        value={filter.field}
                        onValueChange={(v) => updateFilter(filter.id, { field: v })}
                      >
                        <SelectTrigger className="h-8">
                          <SelectValue placeholder="Select field" />
                        </SelectTrigger>
                        <SelectContent>
                          {availableColumns.map((col) => (
                            <SelectItem key={col} value={col}>
                              {col}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>

                    <div className="space-y-1">
                      <Label className="text-xs">Label</Label>
                      <Input
                        className="h-8"
                        placeholder="Display label (optional)"
                        value={filter.label || ""}
                        onChange={(e) =>
                          updateFilter(filter.id, { label: e.target.value || undefined })
                        }
                      />
                    </div>

                    <div className="space-y-1">
                      <Label className="text-xs">Filter Type</Label>
                      <Select
                        value={filter.filter_type}
                        onValueChange={(v) =>
                          updateFilter(filter.id, {
                            filter_type: v as FilterConfig["filter_type"],
                          })
                        }
                      >
                        <SelectTrigger className="h-8">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="select">Single Select</SelectItem>
                          <SelectItem value="multi-select">Multi Select</SelectItem>
                          <SelectItem value="range">Number Range</SelectItem>
                          <SelectItem value="date">Date Range</SelectItem>
                        </SelectContent>
                      </Select>
                    </div>

                    <div className="space-y-1">
                      <Label className="text-xs">Default Value</Label>
                      <Input
                        className="h-8"
                        placeholder="Default (optional)"
                        value={
                          filter.default_value != null
                            ? String(filter.default_value)
                            : ""
                        }
                        onChange={(e) =>
                          updateFilter(filter.id, {
                            default_value: e.target.value || null,
                          })
                        }
                      />
                    </div>
                  </div>
                </div>
              ))}

              <Button onClick={addFilter} variant="outline" size="sm" className="w-full">
                <Plus className="h-4 w-4 mr-2" />
                Add Filter
              </Button>
            </div>
          )}

          {error && <p className="text-sm text-destructive mt-4">{error}</p>}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={handleSave} disabled={isLoading}>
            {isLoading && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            Save Filters
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
