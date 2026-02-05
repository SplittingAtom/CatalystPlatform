"use client";

/**
 * Group By Form
 * Configuration form for group_by operation
 */

import { Plus, X } from "lucide-react";
import { Label } from "@/components/ui/label";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { AggFunction, AggregationSpec } from "../types";

interface GroupByFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
}

const AGG_FUNCTIONS: { value: AggFunction; label: string }[] = [
  { value: "sum", label: "Sum" },
  { value: "mean", label: "Mean" },
  { value: "min", label: "Min" },
  { value: "max", label: "Max" },
  { value: "count", label: "Count" },
  { value: "first", label: "First" },
  { value: "last", label: "Last" },
  { value: "std", label: "Std Dev" },
  { value: "var", label: "Variance" },
  { value: "n_unique", label: "Count Unique" },
  { value: "median", label: "Median" },
];

export function GroupByForm({ config, onChange, columns, columnTypes }: GroupByFormProps) {
  const groupColumns = (config.group_columns as string[]) || [];
  const aggregations = (config.aggregations as AggregationSpec[]) || [];

  function handleToggleGroupColumn(column: string, checked: boolean) {
    const newColumns = checked
      ? [...groupColumns, column]
      : groupColumns.filter((c) => c !== column);
    onChange({ ...config, group_columns: newColumns });
  }

  function handleAddAggregation() {
    const availableColumns = columns.filter((c) => !groupColumns.includes(c));
    if (availableColumns.length === 0) return;

    const newAgg: AggregationSpec = {
      column: availableColumns[0],
      function: "sum",
      alias: undefined,
    };
    onChange({ ...config, aggregations: [...aggregations, newAgg] });
  }

  function handleRemoveAggregation(index: number) {
    const newAggs = aggregations.filter((_, i) => i !== index);
    onChange({ ...config, aggregations: newAggs });
  }

  function handleUpdateAggregation(index: number, updates: Partial<AggregationSpec>) {
    const newAggs = aggregations.map((agg, i) =>
      i === index ? { ...agg, ...updates } : agg
    );
    onChange({ ...config, aggregations: newAggs });
  }

  return (
    <div className="space-y-4">
      {/* Group By Columns */}
      <div className="space-y-2">
        <Label>Group By Columns</Label>
        <ScrollArea className="h-[120px] rounded-md border p-2">
          <div className="space-y-2">
            {columns.map((column) => (
              <div key={column} className="flex items-center space-x-2">
                <Checkbox
                  id={`group-${column}`}
                  checked={groupColumns.includes(column)}
                  onCheckedChange={(checked) =>
                    handleToggleGroupColumn(column, checked as boolean)
                  }
                />
                <label
                  htmlFor={`group-${column}`}
                  className="text-sm flex-1 cursor-pointer"
                >
                  {column}
                </label>
              </div>
            ))}
          </div>
        </ScrollArea>
      </div>

      {/* Aggregations */}
      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <Label>Aggregations</Label>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={handleAddAggregation}
          >
            <Plus className="h-3 w-3 mr-1" />
            Add
          </Button>
        </div>

        <div className="space-y-2">
          {aggregations.map((agg, index) => (
            <div key={index} className="flex items-center gap-2 p-2 border rounded">
              {/* Column */}
              <Select
                value={agg.column}
                onValueChange={(val) =>
                  handleUpdateAggregation(index, { column: val })
                }
              >
                <SelectTrigger className="w-32">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {columns
                    .filter((c) => !groupColumns.includes(c))
                    .map((c) => (
                      <SelectItem key={c} value={c}>
                        {c}
                      </SelectItem>
                    ))}
                </SelectContent>
              </Select>

              {/* Function */}
              <Select
                value={agg.function}
                onValueChange={(val) =>
                  handleUpdateAggregation(index, { function: val as AggFunction })
                }
              >
                <SelectTrigger className="w-28">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {AGG_FUNCTIONS.map((f) => (
                    <SelectItem key={f.value} value={f.value}>
                      {f.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>

              {/* Alias */}
              <Input
                placeholder="Alias (optional)"
                value={agg.alias || ""}
                onChange={(e) =>
                  handleUpdateAggregation(index, {
                    alias: e.target.value || undefined,
                  })
                }
                className="w-28"
              />

              {/* Remove */}
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className="h-8 w-8 text-muted-foreground hover:text-destructive"
                onClick={() => handleRemoveAggregation(index)}
                aria-label="Remove aggregation"
              >
                <X className="h-4 w-4" />
              </Button>
            </div>
          ))}

          {aggregations.length === 0 && (
            <p className="text-sm text-muted-foreground text-center py-4">
              Add aggregations to apply
            </p>
          )}
        </div>
      </div>
    </div>
  );
}
