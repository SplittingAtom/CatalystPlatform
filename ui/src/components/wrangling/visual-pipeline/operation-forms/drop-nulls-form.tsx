"use client";

/**
 * Drop Nulls Form
 * Configuration form for drop_nulls operation
 */

import { Label } from "@/components/ui/label";
import { Checkbox } from "@/components/ui/checkbox";
import { ScrollArea } from "@/components/ui/scroll-area";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";

interface DropNullsFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
}

export function DropNullsForm({ config, onChange, columns, columnTypes }: DropNullsFormProps) {
  const selectedColumns = config.columns as string[] | null;
  const mode = selectedColumns === null ? "any" : "specific";

  function handleModeChange(newMode: string) {
    if (newMode === "any") {
      onChange({ ...config, columns: null });
    } else {
      onChange({ ...config, columns: [] });
    }
  }

  function handleToggleColumn(column: string, checked: boolean) {
    const current = (selectedColumns || []) as string[];
    const newColumns = checked
      ? [...current, column]
      : current.filter((c) => c !== column);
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
      <div className="space-y-2">
        <Label>Drop Mode</Label>
        <RadioGroup value={mode} onValueChange={handleModeChange}>
          <div className="flex items-center space-x-2">
            <RadioGroupItem value="any" id="any" />
            <Label htmlFor="any" className="font-normal">
              Drop rows with null in any column
            </Label>
          </div>
          <div className="flex items-center space-x-2">
            <RadioGroupItem value="specific" id="specific" />
            <Label htmlFor="specific" className="font-normal">
              Drop rows with null in specific columns
            </Label>
          </div>
        </RadioGroup>
      </div>

      {mode === "specific" && (
        <>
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
                    checked={(selectedColumns || []).includes(column)}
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
            {(selectedColumns || []).length} of {columns.length} columns selected
          </p>
        </>
      )}
    </div>
  );
}
