"use client";

/**
 * Drop Form
 * Configuration form for drop operation
 */

import { Label } from "@/components/ui/label";
import { Checkbox } from "@/components/ui/checkbox";
import { ScrollArea } from "@/components/ui/scroll-area";

interface DropFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
}

export function DropForm({ config, onChange, columns, columnTypes }: DropFormProps) {
  const selectedColumns = (config.columns as string[]) || [];

  function handleToggleColumn(column: string, checked: boolean) {
    const newColumns = checked
      ? [...selectedColumns, column]
      : selectedColumns.filter((c) => c !== column);
    onChange({ ...config, columns: newColumns });
  }

  function handleClearAll() {
    onChange({ ...config, columns: [] });
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <Label>Columns to Drop</Label>
        <button
          type="button"
          className="text-xs text-muted-foreground hover:underline"
          onClick={handleClearAll}
        >
          Clear
        </button>
      </div>

      <ScrollArea className="h-[200px] rounded-md border p-2">
        <div className="space-y-2">
          {columns.map((column) => (
            <div key={column} className="flex items-center space-x-2">
              <Checkbox
                id={`drop-${column}`}
                checked={selectedColumns.includes(column)}
                onCheckedChange={(checked) =>
                  handleToggleColumn(column, checked as boolean)
                }
              />
              <label
                htmlFor={`drop-${column}`}
                className="text-sm flex-1 cursor-pointer"
              >
                {column}
              </label>
              <span className="text-xs text-muted-foreground">
                {columnTypes[column] || "unknown"}
              </span>
            </div>
          ))}
        </div>
      </ScrollArea>

      <p className="text-xs text-muted-foreground">
        {selectedColumns.length} columns selected for removal
      </p>
    </div>
  );
}
