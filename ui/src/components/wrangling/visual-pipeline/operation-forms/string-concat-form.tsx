"use client";

/**
 * String Concat Form
 * Configuration form for str_concat operation
 */

import { Label } from "@/components/ui/label";
import { Input } from "@/components/ui/input";
import { Checkbox } from "@/components/ui/checkbox";
import { ScrollArea } from "@/components/ui/scroll-area";

interface StringConcatFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
}

export function StringConcatForm({ config, onChange, columns, columnTypes }: StringConcatFormProps) {
  const selectedColumns = (config.columns as string[]) || [];
  const separator = (config.separator as string) || "";
  const output_column = (config.output_column as string) || "";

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
        <Label>Columns to Concatenate</Label>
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

      <ScrollArea className="h-[160px] rounded-md border p-2">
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
        {selectedColumns.length} columns selected (order matters)
      </p>

      <div className="space-y-2">
        <Label>Separator</Label>
        <Input
          type="text"
          placeholder="Leave empty for no separator"
          value={separator}
          onChange={(e) => onChange({ ...config, separator: e.target.value })}
          className="w-full"
        />
        <p className="text-xs text-muted-foreground">
          String to insert between concatenated values
        </p>
      </div>

      <div className="space-y-2">
        <Label>Output Column Name</Label>
        <Input
          type="text"
          placeholder="concatenated"
          value={output_column}
          onChange={(e) => onChange({ ...config, output_column: e.target.value })}
          className="w-full"
        />
        <p className="text-xs text-muted-foreground">
          Name for the new concatenated column (required)
        </p>
      </div>
    </div>
  );
}
