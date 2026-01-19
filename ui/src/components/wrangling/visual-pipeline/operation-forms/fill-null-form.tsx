"use client";

/**
 * Fill Null Form
 * Configuration form for fill_null operation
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
import { FillNullStrategy } from "../types";

interface FillNullFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
}

const STRATEGIES: { value: FillNullStrategy; label: string; needsValue: boolean }[] = [
  { value: "value", label: "Constant Value", needsValue: true },
  { value: "forward", label: "Forward Fill", needsValue: false },
  { value: "backward", label: "Backward Fill", needsValue: false },
  { value: "mean", label: "Mean", needsValue: false },
  { value: "min", label: "Minimum", needsValue: false },
  { value: "max", label: "Maximum", needsValue: false },
  { value: "zero", label: "Zero", needsValue: false },
];

export function FillNullForm({ config, onChange, columns, columnTypes }: FillNullFormProps) {
  const column = (config.column as string) || "";
  const strategy = (config.strategy as FillNullStrategy) || "value";
  const value = config.value ?? "";
  const outputColumn = (config.output_column as string) || "";

  const currentStrategy = STRATEGIES.find((s) => s.value === strategy);
  const needsValue = currentStrategy?.needsValue ?? false;

  return (
    <div className="space-y-4">
      {/* Column */}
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

      {/* Strategy */}
      <div className="space-y-2">
        <Label>Fill Strategy</Label>
        <Select
          value={strategy}
          onValueChange={(val) => onChange({ ...config, strategy: val })}
        >
          <SelectTrigger>
            <SelectValue placeholder="Select strategy" />
          </SelectTrigger>
          <SelectContent>
            {STRATEGIES.map((s) => (
              <SelectItem key={s.value} value={s.value}>
                {s.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      {/* Value (for "value" strategy) */}
      {needsValue && (
        <div className="space-y-2">
          <Label>Fill Value</Label>
          <Input
            value={String(value)}
            onChange={(e) => onChange({ ...config, value: e.target.value })}
            placeholder="Enter fill value"
          />
        </div>
      )}

      {/* Output Column (optional) */}
      <div className="space-y-2">
        <Label>Output Column (optional)</Label>
        <Input
          value={outputColumn}
          onChange={(e) =>
            onChange({ ...config, output_column: e.target.value || null })
          }
          placeholder="Leave empty to modify in place"
        />
        <p className="text-xs text-muted-foreground">
          If specified, creates a new column instead of modifying the original
        </p>
      </div>
    </div>
  );
}
