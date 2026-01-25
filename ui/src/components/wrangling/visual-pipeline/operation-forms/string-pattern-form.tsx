"use client";

/**
 * String Pattern Form
 * Form for pattern-based string operations (replace, extract, contains)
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

interface StringPatternFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
  operationType: "str_replace" | "str_extract" | "str_contains";
}

export function StringPatternForm({
  config,
  onChange,
  columns,
  columnTypes,
  operationType,
}: StringPatternFormProps) {
  const column = (config.column as string) || "";
  const pattern = (config.pattern as string) || "";
  const output_column = config.output_column as string | undefined;
  const literal = (config.literal as boolean) ?? false;
  const replacement = operationType === "str_replace" ? (config.replacement as string) || "" : undefined;
  const group_index = operationType === "str_extract" ? (config.group_index as number) || 1 : undefined;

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
        <Label>Pattern</Label>
        <Input
          type="text"
          placeholder={literal ? "Search string" : "Regular expression"}
          value={pattern}
          onChange={(e) => onChange({ ...config, pattern: e.target.value })}
          className="w-full font-mono text-sm"
        />
        <p className="text-xs text-muted-foreground">
          {literal ? "Literal string to search for" : "Regular expression pattern"}
        </p>
      </div>

      {operationType === "str_replace" && (
        <div className="space-y-2">
          <Label>Replacement</Label>
          <Input
            type="text"
            placeholder="Replacement string"
            value={replacement}
            onChange={(e) => onChange({ ...config, replacement: e.target.value })}
            className="w-full"
          />
          <p className="text-xs text-muted-foreground">
            String to replace the pattern with
          </p>
        </div>
      )}

      {operationType === "str_extract" && (
        <div className="space-y-2">
          <Label>Capture Group Index</Label>
          <Input
            type="number"
            min={0}
            value={group_index}
            onChange={(e) => {
              const val = parseInt(e.target.value, 10);
              if (!isNaN(val) && val >= 0) {
                onChange({ ...config, group_index: val });
              }
            }}
            className="w-full"
          />
          <p className="text-xs text-muted-foreground">
            Which capture group to extract (0 for entire match)
          </p>
        </div>
      )}

      {(operationType === "str_replace" || operationType === "str_contains") && (
        <div className="flex items-center justify-between">
          <div className="space-y-0.5">
            <Label>Literal String</Label>
            <p className="text-xs text-muted-foreground">
              {literal ? "Treat as plain text" : "Treat as regex"}
            </p>
          </div>
          <Switch
            checked={literal}
            onCheckedChange={(checked) => onChange({ ...config, literal: checked })}
          />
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
