"use client";

/**
 * Sort Form
 * Configuration form for sort operation
 */

import { Plus, X, ArrowUp, ArrowDown } from "lucide-react";
import { Label } from "@/components/ui/label";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

interface SortFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
}

export function SortForm({ config, onChange, columns, columnTypes }: SortFormProps) {
  const sortColumns = (config.columns as string[]) || [];
  const descending = config.descending;
  const nullsLast = (config.nulls_last as boolean) ?? true;

  // Handle descending as array or single boolean
  const descendingArray: boolean[] = Array.isArray(descending)
    ? descending
    : sortColumns.map(() => !!descending);

  function handleAddColumn() {
    const availableColumns = columns.filter((c) => !sortColumns.includes(c));
    if (availableColumns.length === 0) return;

    const newColumns = [...sortColumns, availableColumns[0]];
    const newDescending = [...descendingArray, false];
    onChange({ ...config, columns: newColumns, descending: newDescending });
  }

  function handleRemoveColumn(index: number) {
    const newColumns = sortColumns.filter((_, i) => i !== index);
    const newDescending = descendingArray.filter((_, i) => i !== index);
    onChange({ ...config, columns: newColumns, descending: newDescending });
  }

  function handleColumnChange(index: number, column: string) {
    const newColumns = [...sortColumns];
    newColumns[index] = column;
    onChange({ ...config, columns: newColumns });
  }

  function handleDirectionToggle(index: number) {
    const newDescending = [...descendingArray];
    newDescending[index] = !newDescending[index];
    onChange({ ...config, descending: newDescending });
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <Label>Sort Columns</Label>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={handleAddColumn}
          disabled={sortColumns.length >= columns.length}
        >
          <Plus className="h-3 w-3 mr-1" />
          Add
        </Button>
      </div>

      <div className="space-y-2">
        {sortColumns.map((col, index) => (
          <div key={index} className="flex items-center gap-2">
            <Select
              value={col}
              onValueChange={(val) => handleColumnChange(index, val)}
            >
              <SelectTrigger className="flex-1">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {columns.map((c) => (
                  <SelectItem
                    key={c}
                    value={c}
                    disabled={sortColumns.includes(c) && c !== col}
                  >
                    {c}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>

            <Button
              type="button"
              variant="outline"
              size="icon"
              className="h-8 w-8"
              onClick={() => handleDirectionToggle(index)}
              title={descendingArray[index] ? "Descending" : "Ascending"}
              aria-label={descendingArray[index] ? "Sort descending" : "Sort ascending"}
            >
              {descendingArray[index] ? (
                <ArrowDown className="h-4 w-4" />
              ) : (
                <ArrowUp className="h-4 w-4" />
              )}
            </Button>

            <Button
              type="button"
              variant="ghost"
              size="icon"
              className="h-8 w-8 text-muted-foreground hover:text-destructive"
              onClick={() => handleRemoveColumn(index)}
              aria-label="Remove sort column"
            >
              <X className="h-4 w-4" />
            </Button>
          </div>
        ))}

        {sortColumns.length === 0 && (
          <p className="text-sm text-muted-foreground text-center py-4">
            Add columns to sort by
          </p>
        )}
      </div>

      <div className="flex items-center justify-between">
        <Label htmlFor="nulls-last">Nulls Last</Label>
        <Switch
          id="nulls-last"
          checked={nullsLast}
          onCheckedChange={(checked) =>
            onChange({ ...config, nulls_last: checked })
          }
        />
      </div>
    </div>
  );
}
