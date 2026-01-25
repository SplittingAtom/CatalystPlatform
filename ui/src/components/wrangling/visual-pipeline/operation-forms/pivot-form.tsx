"use client";

/**
 * Pivot Form
 * Configuration form for pivot operation (convert long to wide format)
 */

import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Checkbox } from "@/components/ui/checkbox";
import { ScrollArea } from "@/components/ui/scroll-area";
import { AggFunction } from "../types";

interface PivotFormProps {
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
  { value: "median", label: "Median" },
];

export function PivotForm({ config, onChange, columns, columnTypes }: PivotFormProps) {
  const on = (config.on as string) || "";
  const index = (config.index as string[]) || [];
  const values = (config.values as string) || "";
  const aggregate = (config.aggregate as AggFunction) || "sum";

  function handleToggleIndex(column: string, checked: boolean) {
    const newIndex = checked
      ? [...index, column]
      : index.filter((c) => c !== column);
    onChange({ ...config, index: newIndex });
  }

  return (
    <div className="space-y-4">
      <div className="space-y-2">
        <Label>Pivot Column</Label>
        <Select
          value={on}
          onValueChange={(val) => onChange({ ...config, on: val })}
        >
          <SelectTrigger>
            <SelectValue placeholder="Select column" />
          </SelectTrigger>
          <SelectContent>
            {columns.map((col) => (
              <SelectItem key={col} value={col}>
                {col}
                <span className="text-xs text-muted-foreground ml-2">
                  ({columnTypes[col] || "unknown"})
                </span>
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <p className="text-xs text-muted-foreground">
          Column whose unique values will become new columns
        </p>
      </div>

      <div className="space-y-2">
        <Label>Index Columns</Label>
        <ScrollArea className="h-[120px] rounded-md border p-2">
          <div className="space-y-2">
            {columns.map((column) => (
              <div key={column} className="flex items-center space-x-2">
                <Checkbox
                  id={`idx-${column}`}
                  checked={index.includes(column)}
                  onCheckedChange={(checked) =>
                    handleToggleIndex(column, checked as boolean)
                  }
                />
                <label
                  htmlFor={`idx-${column}`}
                  className="text-sm flex-1 cursor-pointer"
                >
                  {column}
                </label>
                <span className="text-xs text-muted-foreground">
                  {columnTypes[column] || "unknown"}
                </span>
              </div>
            ))}
          </div>
        </ScrollArea>
        <p className="text-xs text-muted-foreground">
          Columns to use as row identifiers
        </p>
      </div>

      <div className="space-y-2">
        <Label>Values Column</Label>
        <Select
          value={values}
          onValueChange={(val) => onChange({ ...config, values: val })}
        >
          <SelectTrigger>
            <SelectValue placeholder="Select column" />
          </SelectTrigger>
          <SelectContent>
            {columns.map((col) => (
              <SelectItem key={col} value={col}>
                {col}
                <span className="text-xs text-muted-foreground ml-2">
                  ({columnTypes[col] || "unknown"})
                </span>
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <p className="text-xs text-muted-foreground">
          Column containing values to aggregate
        </p>
      </div>

      <div className="space-y-2">
        <Label>Aggregation Function</Label>
        <Select
          value={aggregate}
          onValueChange={(val) => onChange({ ...config, aggregate: val })}
        >
          <SelectTrigger>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {AGG_FUNCTIONS.map((fn) => (
              <SelectItem key={fn.value} value={fn.value}>
                {fn.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
    </div>
  );
}
