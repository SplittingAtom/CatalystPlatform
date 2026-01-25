"use client";

/**
 * Flatten Form
 * Configuration form for flatten operation (flatten struct/nested column)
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

interface FlattenFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
}

export function FlattenForm({ config, onChange, columns, columnTypes }: FlattenFormProps) {
  const column = (config.column as string) || "";

  return (
    <div className="space-y-4">
      <Alert>
        <Info className="h-4 w-4" />
        <AlertDescription className="text-xs">
          Flattens a struct/nested column into separate top-level columns
        </AlertDescription>
      </Alert>

      <div className="space-y-2">
        <Label>Struct Column</Label>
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
          Column containing struct/nested values to flatten
        </p>
      </div>

      <div className="space-y-1 text-xs text-muted-foreground p-2 bg-muted rounded">
        <p className="font-semibold">Example:</p>
        <p>Input: user = {`{name: "John", age: 30}`}</p>
        <p>Output: user.name = "John", user.age = 30</p>
      </div>
    </div>
  );
}
