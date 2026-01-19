"use client";

/**
 * Select Form
 * Configuration form for select operation
 */

import { Label } from "@/components/ui/label";
import { Checkbox } from "@/components/ui/checkbox";
import { ScrollArea } from "@/components/ui/scroll-area";

interface SelectFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
}

export function SelectForm({ config, onChange, columns, columnTypes }: SelectFormProps) {
  const selectedColumns = (config.columns as string[]) || [];

  function handleToggleColumn(column: string, checked: boolean) {
    const newColumns = checked
      ? [...selectedColumns, column]
      : selectedColumns.filter((c) => c !== column);
    onChange({ ...config, columns: newColumns });
  }

  function handleSelectAll() {
    onChange({ ...config, columns: [...columns] });
  }

  function handleClearAll() {
    onChange({ ...config, columns: [] });
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <Label>Select Columns</Label>
        <div className="flex gap-2">
          <button
            type="button"
            className="text-xs text-primary hover:underline"
            onClick={handleSelectAll}
          >
            Select All
          </button>
          <button
            type="button"
            className="text-xs text-muted-foreground hover:underline"
            onClick={handleClearAll}
          >
            Clear
          </button>
        </div>
      </div>

      <ScrollArea className="h-[200px] rounded-md border p-2">
        <div className="space-y-2">
          {columns.map((column) => (
            <div key={column} className="flex items-center space-x-2">
              <Checkbox
                id={`col-${column}`}
                checked={selectedColumns.includes(column)}
                onCheckedChange={(checked) =>
                  handleToggleColumn(column, checked as boolean)
                }
              />
              <label
                htmlFor={`col-${column}`}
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
        {selectedColumns.length} of {columns.length} columns selected
      </p>
    </div>
  );
}
