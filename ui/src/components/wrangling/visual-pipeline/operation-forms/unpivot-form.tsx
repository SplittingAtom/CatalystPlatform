"use client";

/**
 * Unpivot Form
 * Configuration form for unpivot/melt operation (convert wide to long format)
 */

import { Label } from "@/components/ui/label";
import { Input } from "@/components/ui/input";
import { Checkbox } from "@/components/ui/checkbox";
import { ScrollArea } from "@/components/ui/scroll-area";

interface UnpivotFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
}

export function UnpivotForm({ config, onChange, columns, columnTypes }: UnpivotFormProps) {
  const on = (config.on as string[]) || [];
  const index = (config.index as string[] | null) ?? null;
  const variable_name = (config.variable_name as string) || "variable";
  const value_name = (config.value_name as string) || "value";

  function handleToggleOn(column: string, checked: boolean) {
    const newOn = checked
      ? [...on, column]
      : on.filter((c) => c !== column);
    onChange({ ...config, on: newOn });
  }

  function handleToggleIndex(column: string, checked: boolean) {
    const currentIndex = index || [];
    const newIndex = checked
      ? [...currentIndex, column]
      : currentIndex.filter((c) => c !== column);
    onChange({ ...config, index: newIndex.length > 0 ? newIndex : null });
  }

  function handleSelectAllOn() {
    onChange({ ...config, on: [...columns] });
  }

  function handleClearAllOn() {
    onChange({ ...config, on: [] });
  }

  return (
    <div className="space-y-4">
      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <Label>Columns to Unpivot</Label>
          <div className="flex gap-2">
            <button
              type="button"
              className="text-xs text-primary hover:underline"
              onClick={handleSelectAllOn}
            >
              Select All
            </button>
            <button
              type="button"
              className="text-xs text-muted-foreground hover:underline"
              onClick={handleClearAllOn}
            >
              Clear
            </button>
          </div>
        </div>
        <ScrollArea className="h-[120px] rounded-md border p-2">
          <div className="space-y-2">
            {columns.map((column) => (
              <div key={column} className="flex items-center space-x-2">
                <Checkbox
                  id={`on-${column}`}
                  checked={on.includes(column)}
                  onCheckedChange={(checked) =>
                    handleToggleOn(column, checked as boolean)
                  }
                />
                <label
                  htmlFor={`on-${column}`}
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
          {on.length} columns selected to unpivot
        </p>
      </div>

      <div className="space-y-2">
        <Label>Index Columns (Optional)</Label>
        <ScrollArea className="h-[100px] rounded-md border p-2">
          <div className="space-y-2">
            {columns.map((column) => (
              <div key={column} className="flex items-center space-x-2">
                <Checkbox
                  id={`idx-${column}`}
                  checked={(index || []).includes(column)}
                  onCheckedChange={(checked) =>
                    handleToggleIndex(column, checked as boolean)
                  }
                />
                <label
                  htmlFor={`idx-${column}`}
                  className="text-sm flex-1 cursor-pointer"
                >
                  {column}
                </label>
              </div>
            ))}
          </div>
        </ScrollArea>
        <p className="text-xs text-muted-foreground">
          Columns to keep as identifiers
        </p>
      </div>

      <div className="space-y-2">
        <Label>Variable Column Name</Label>
        <Input
          type="text"
          value={variable_name}
          onChange={(e) => onChange({ ...config, variable_name: e.target.value })}
          className="w-full"
        />
        <p className="text-xs text-muted-foreground">
          Name for the new column containing original column names
        </p>
      </div>

      <div className="space-y-2">
        <Label>Value Column Name</Label>
        <Input
          type="text"
          value={value_name}
          onChange={(e) => onChange({ ...config, value_name: e.target.value })}
          className="w-full"
        />
        <p className="text-xs text-muted-foreground">
          Name for the new column containing values
        </p>
      </div>
    </div>
  );
}
