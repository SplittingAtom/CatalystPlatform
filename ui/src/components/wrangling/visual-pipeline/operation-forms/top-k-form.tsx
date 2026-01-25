"use client";

/**
 * Top K Form
 * Configuration form for top_k operation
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

interface TopKFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
}

export function TopKForm({ config, onChange, columns, columnTypes }: TopKFormProps) {
  const k = (config.k as number) || 10;
  const column = (config.column as string) || "";
  const descending = (config.descending as boolean) ?? true;

  function handleKChange(value: string) {
    const parsed = parseInt(value, 10);
    if (!isNaN(parsed) && parsed > 0) {
      onChange({ ...config, k: parsed });
    }
  }

  return (
    <div className="space-y-4">
      <div className="space-y-2">
        <Label>K (Number of Rows)</Label>
        <Input
          type="number"
          min={1}
          value={k}
          onChange={(e) => handleKChange(e.target.value)}
          className="w-full"
        />
        <p className="text-xs text-muted-foreground">
          Number of top rows to return
        </p>
      </div>

      <div className="space-y-2">
        <Label>Sort By Column</Label>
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

      <div className="flex items-center justify-between">
        <div className="space-y-0.5">
          <Label>Sort Descending</Label>
          <p className="text-xs text-muted-foreground">
            {descending ? "Largest values first" : "Smallest values first"}
          </p>
        </div>
        <Switch
          checked={descending}
          onCheckedChange={(checked) => onChange({ ...config, descending: checked })}
        />
      </div>
    </div>
  );
}
