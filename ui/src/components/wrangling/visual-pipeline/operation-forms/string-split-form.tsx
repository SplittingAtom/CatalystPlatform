"use client";

/**
 * String Split Form
 * Configuration form for str_split operation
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

interface StringSplitFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
}

export function StringSplitForm({ config, onChange, columns, columnTypes }: StringSplitFormProps) {
  const column = (config.column as string) || "";
  const separator = (config.separator as string) || "";
  const output_column = config.output_column as string | undefined;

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
        <Label>Separator</Label>
        <Input
          type="text"
          placeholder=","
          value={separator}
          onChange={(e) => onChange({ ...config, separator: e.target.value })}
          className="w-full"
        />
        <p className="text-xs text-muted-foreground">
          Character or string to split on
        </p>
      </div>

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
          Name for new column containing list of split values
        </p>
      </div>

      <div className="space-y-1 text-xs text-muted-foreground p-2 bg-muted rounded">
        <p className="font-semibold">Example:</p>
        <p>Input: "a,b,c"</p>
        <p>Output: ["a", "b", "c"]</p>
      </div>
    </div>
  );
}
