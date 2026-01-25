"use client";

/**
 * Rolling Form
 * Configuration form for rolling calculation operation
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
import { Switch } from "@/components/ui/switch";
import { RollingFunction } from "../types";

interface RollingFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
}

const ROLLING_FUNCTIONS: { value: RollingFunction; label: string }[] = [
  { value: "sum", label: "Sum" },
  { value: "mean", label: "Mean" },
  { value: "min", label: "Min" },
  { value: "max", label: "Max" },
  { value: "std", label: "Standard Deviation" },
  { value: "var", label: "Variance" },
];

export function RollingForm({ config, onChange, columns, columnTypes }: RollingFormProps) {
  const column = (config.column as string) || "";
  const func = (config.function as RollingFunction) || "mean";
  const window_size = (config.window_size as number) || 3;
  const min_periods = config.min_periods as number | undefined;
  const center = (config.center as boolean) ?? false;
  const output_column = (config.output_column as string) || "";

  function handleWindowSizeChange(value: string) {
    const parsed = parseInt(value, 10);
    if (!isNaN(parsed) && parsed > 0) {
      onChange({ ...config, window_size: parsed });
    }
  }

  function handleMinPeriodsChange(value: string) {
    if (value === "") {
      onChange({ ...config, min_periods: undefined });
    } else {
      const parsed = parseInt(value, 10);
      if (!isNaN(parsed) && parsed > 0) {
        onChange({ ...config, min_periods: parsed });
      }
    }
  }

  return (
    <div className="space-y-4">
      <div className="space-y-2">
        <Label>Column</Label>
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

      <div className="space-y-2">
        <Label>Rolling Function</Label>
        <Select
          value={func}
          onValueChange={(val) => onChange({ ...config, function: val })}
        >
          <SelectTrigger>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {ROLLING_FUNCTIONS.map((fn) => (
              <SelectItem key={fn.value} value={fn.value}>
                {fn.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      <div className="space-y-2">
        <Label>Window Size</Label>
        <Input
          type="number"
          min={1}
          value={window_size}
          onChange={(e) => handleWindowSizeChange(e.target.value)}
          className="w-full"
        />
        <p className="text-xs text-muted-foreground">
          Number of rows in the rolling window
        </p>
      </div>

      <div className="space-y-2">
        <Label>Minimum Periods (Optional)</Label>
        <Input
          type="number"
          min={1}
          value={min_periods ?? ""}
          onChange={(e) => handleMinPeriodsChange(e.target.value)}
          placeholder="Leave empty to use window size"
          className="w-full"
        />
        <p className="text-xs text-muted-foreground">
          Minimum observations required to have a value
        </p>
      </div>

      <div className="flex items-center justify-between">
        <div className="space-y-0.5">
          <Label>Center Window</Label>
          <p className="text-xs text-muted-foreground">
            {center ? "Window centered on current row" : "Window before current row"}
          </p>
        </div>
        <Switch
          checked={center}
          onCheckedChange={(checked) => onChange({ ...config, center: checked })}
        />
      </div>

      <div className="space-y-2">
        <Label>Output Column Name</Label>
        <Input
          type="text"
          placeholder="rolling_result"
          value={output_column}
          onChange={(e) => onChange({ ...config, output_column: e.target.value })}
          className="w-full"
        />
      </div>

      <div className="text-xs text-muted-foreground p-2 bg-muted rounded">
        <p className="font-semibold mb-1">Example:</p>
        <p>Window size 3: Calculates {func} over current row and 2 previous rows</p>
      </div>
    </div>
  );
}
