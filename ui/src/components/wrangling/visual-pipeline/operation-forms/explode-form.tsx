"use client";

/**
 * Explode Form
 * Configuration form for explode operation (expand list column into multiple rows)
 */

import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Info } from "lucide-react";

interface ExplodeFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
}

export function ExplodeForm({ config, onChange, columns, columnTypes }: ExplodeFormProps) {
  const column = (config.column as string) || "";

  return (
    <div className="space-y-4">
      <Alert>
        <Info className="h-4 w-4" />
        <AlertDescription className="text-xs">
          Explodes a list column into multiple rows, duplicating other column values
        </AlertDescription>
      </Alert>

      <div className="space-y-2">
        <Label>List Column</Label>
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
        <p className="text-xs text-muted-foreground">
          Column containing list/array values to explode
        </p>
      </div>

      <div className="space-y-1 text-xs text-muted-foreground p-2 bg-muted rounded">
        <p className="font-semibold">Example:</p>
        <p>Input: tags = ["a", "b", "c"]</p>
        <p>Output: 3 rows with tags = "a", "b", "c"</p>
      </div>
    </div>
  );
}
