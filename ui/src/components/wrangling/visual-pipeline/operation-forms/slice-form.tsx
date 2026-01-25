"use client";

/**
 * Slice Form
 * Configuration form for slice operation
 */

import { Label } from "@/components/ui/label";
import { Input } from "@/components/ui/input";

interface SliceFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
}

export function SliceForm({ config, onChange }: SliceFormProps) {
  const offset = (config.offset as number) || 0;
  const length = (config.length as number) || 100;

  function handleOffsetChange(value: string) {
    const parsed = parseInt(value, 10);
    if (!isNaN(parsed) && parsed >= 0) {
      onChange({ ...config, offset: parsed });
    }
  }

  function handleLengthChange(value: string) {
    const parsed = parseInt(value, 10);
    if (!isNaN(parsed) && parsed > 0) {
      onChange({ ...config, length: parsed });
    }
  }

  return (
    <div className="space-y-4">
      <div className="space-y-2">
        <Label>Offset</Label>
        <Input
          type="number"
          min={0}
          value={offset}
          onChange={(e) => handleOffsetChange(e.target.value)}
          className="w-full"
        />
        <p className="text-xs text-muted-foreground">
          Number of rows to skip from the start
        </p>
      </div>

      <div className="space-y-2">
        <Label>Length</Label>
        <Input
          type="number"
          min={1}
          value={length}
          onChange={(e) => handleLengthChange(e.target.value)}
          className="w-full"
        />
        <p className="text-xs text-muted-foreground">
          Number of rows to return
        </p>
      </div>

      <div className="text-xs text-muted-foreground p-2 bg-muted rounded">
        Will return rows from index {offset} to {offset + length - 1}
      </div>
    </div>
  );
}
