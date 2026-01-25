"use client";

/**
 * DateTime Form
 * Configuration form for datetime operations (extract, truncate, offset)
 */

import { Label } from "@/components/ui/label";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { DateTimeComponent } from "../types";

interface DateTimeFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
  operationType: "dt_extract" | "dt_truncate" | "dt_offset";
}

const DT_COMPONENTS: { value: DateTimeComponent; label: string }[] = [
  { value: "year", label: "Year" },
  { value: "month", label: "Month" },
  { value: "day", label: "Day" },
  { value: "hour", label: "Hour" },
  { value: "minute", label: "Minute" },
  { value: "second", label: "Second" },
  { value: "weekday", label: "Weekday" },
  { value: "week", label: "Week" },
  { value: "day_of_year", label: "Day of Year" },
  { value: "quarter", label: "Quarter" },
];

export function DateTimeForm({
  config,
  onChange,
  columns,
  columnTypes,
  operationType,
}: DateTimeFormProps) {
  const column = (config.column as string) || "";
  const output_column = config.output_column as string | undefined;
  const component = operationType === "dt_extract" ? (config.component as DateTimeComponent) || "year" : undefined;
  const every = operationType === "dt_truncate" ? (config.every as string) || "1d" : undefined;
  const offset = operationType === "dt_offset" ? (config.offset as string) || "1d" : undefined;

  return (
    <div className="space-y-4">
      <div className="space-y-2">
        <Label>DateTime Column</Label>
        <Select
          value={column}
          onValueChange={(val) => onChange({ ...config, column: val })}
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
      </div>

      {operationType === "dt_extract" && (
        <div className="space-y-2">
          <Label>Component to Extract</Label>
          <Select
            value={component}
            onValueChange={(val) => onChange({ ...config, component: val })}
          >
            <SelectTrigger>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {DT_COMPONENTS.map((comp) => (
                <SelectItem key={comp.value} value={comp.value}>
                  {comp.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <p className="text-xs text-muted-foreground">
            Extract specific component from datetime
          </p>
        </div>
      )}

      {operationType === "dt_truncate" && (
        <div className="space-y-2">
          <Label>Truncate Interval</Label>
          <Input
            type="text"
            placeholder="1d"
            value={every}
            onChange={(e) => onChange({ ...config, every: e.target.value })}
            className="w-full font-mono"
          />
          <p className="text-xs text-muted-foreground">
            Truncate to interval (e.g., "1d" for day, "1h" for hour, "1w" for week)
          </p>
          <div className="text-xs text-muted-foreground space-y-1">
            <p className="font-semibold">Examples:</p>
            <p>"1d" - Truncate to day</p>
            <p>"1h" - Truncate to hour</p>
            <p>"1w" - Truncate to week</p>
            <p>"1mo" - Truncate to month</p>
          </div>
        </div>
      )}

      {operationType === "dt_offset" && (
        <div className="space-y-2">
          <Label>Offset Duration</Label>
          <Input
            type="text"
            placeholder="1d"
            value={offset}
            onChange={(e) => onChange({ ...config, offset: e.target.value })}
            className="w-full font-mono"
          />
          <p className="text-xs text-muted-foreground">
            Add/subtract duration (e.g., "1d" for +1 day, "-1h" for -1 hour)
          </p>
          <div className="text-xs text-muted-foreground space-y-1">
            <p className="font-semibold">Examples:</p>
            <p>"1d" - Add 1 day</p>
            <p>"-1h" - Subtract 1 hour</p>
            <p>"7d" - Add 7 days</p>
            <p>"-1mo" - Subtract 1 month</p>
          </div>
        </div>
      )}

      <div className="space-y-2">
        <Label>Output Column (Optional)</Label>
        <Input
          type="text"
          placeholder="Leave empty to modify in-place"
          value={output_column ?? ""}
          onChange={(e) =>
            onChange({
              ...config,
              output_column: e.target.value || undefined,
            })
          }
          className="w-full"
        />
        <p className="text-xs text-muted-foreground">
          Name for new column. If empty, modifies the original column.
        </p>
      </div>
    </div>
  );
}
