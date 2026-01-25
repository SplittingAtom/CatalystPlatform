"use client";

/**
 * String Transform Form
 * Generic form for simple string transformations (lower, upper, strip)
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

interface StringTransformFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
  operationType: "str_lower" | "str_upper" | "str_strip";
}

export function StringTransformForm({
  config,
  onChange,
  columns,
  columnTypes,
  operationType,
}: StringTransformFormProps) {
  const column = (config.column as string) || "";
  const output_column = config.output_column as string | undefined;
  const characters = operationType === "str_strip" ? (config.characters as string | undefined) : undefined;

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

      {operationType === "str_strip" && (
        <div className="space-y-2">
          <Label>Characters to Strip (Optional)</Label>
          <Input
            type="text"
            placeholder="Leave empty for whitespace"
            value={characters ?? ""}
            onChange={(e) =>
              onChange({
                ...config,
                characters: e.target.value || undefined,
              })
            }
            className="w-full"
          />
          <p className="text-xs text-muted-foreground">
            Specific characters to remove. Leave empty to strip whitespace.
          </p>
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
