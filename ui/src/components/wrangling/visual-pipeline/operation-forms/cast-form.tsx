"use client";

/**
 * Cast Form
 * Configuration form for cast operation
 */

import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { DataType } from "../types";

interface CastFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
}

const DATA_TYPES: { value: DataType; label: string; description: string }[] = [
  { value: "string", label: "String", description: "Text values" },
  { value: "int32", label: "Int32", description: "32-bit integer" },
  { value: "int64", label: "Int64", description: "64-bit integer" },
  { value: "float32", label: "Float32", description: "32-bit float" },
  { value: "float64", label: "Float64", description: "64-bit float" },
  { value: "boolean", label: "Boolean", description: "True/False" },
  { value: "date", label: "Date", description: "Date (no time)" },
  { value: "datetime", label: "DateTime", description: "Date and time" },
];

export function CastForm({ config, onChange, columns, columnTypes }: CastFormProps) {
  const column = (config.column as string) || "";
  const dtype = (config.dtype as DataType) || "string";

  const currentType = column ? columnTypes[column] : null;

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
        {currentType && (
          <p className="text-xs text-muted-foreground">
            Current type: {currentType}
          </p>
        )}
      </div>

      {/* Target Type */}
      <div className="space-y-2">
        <Label>Target Type</Label>
        <Select
          value={dtype}
          onValueChange={(val) => onChange({ ...config, dtype: val })}
        >
          <SelectTrigger>
            <SelectValue placeholder="Select type" />
          </SelectTrigger>
          <SelectContent>
            {DATA_TYPES.map((dt) => (
              <SelectItem key={dt.value} value={dt.value}>
                <div className="flex flex-col">
                  <span>{dt.label}</span>
                  <span className="text-xs text-muted-foreground">
                    {dt.description}
                  </span>
                </div>
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
    </div>
  );
}
