"use client";

/**
 * Unique Form
 * Configuration form for unique operation
 */

import { Label } from "@/components/ui/label";
import { Checkbox } from "@/components/ui/checkbox";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { UniqueKeep } from "../types";

interface UniqueFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
}

const KEEP_OPTIONS: { value: UniqueKeep; label: string; description: string }[] = [
  { value: "first", label: "First", description: "Keep first occurrence" },
  { value: "last", label: "Last", description: "Keep last occurrence" },
  { value: "any", label: "Any", description: "Keep any occurrence" },
  { value: "none", label: "None", description: "Remove all duplicates" },
];

export function UniqueForm({ config, onChange, columns, columnTypes }: UniqueFormProps) {
  const selectedColumns = (config.columns as string[] | null) || null;
  const keep = (config.keep as UniqueKeep) || "first";

  const useAllColumns = selectedColumns === null;

  function handleToggleColumn(column: string, checked: boolean) {
    if (useAllColumns) {
      // Switching from "all" to specific columns
      const newColumns = checked ? [column] : [];
      onChange({ ...config, columns: newColumns });
    } else {
      const newColumns = checked
        ? [...selectedColumns!, column]
        : selectedColumns!.filter((c) => c !== column);
      onChange({ ...config, columns: newColumns.length > 0 ? newColumns : null });
    }
  }

  function handleUseAllColumns(checked: boolean) {
    onChange({ ...config, columns: checked ? null : [] });
  }

  return (
    <div className="space-y-4">
      {/* Keep strategy */}
      <div className="space-y-2">
        <Label>Keep Strategy</Label>
        <Select
          value={keep}
          onValueChange={(val) => onChange({ ...config, keep: val })}
        >
          <SelectTrigger>
            <SelectValue placeholder="Select strategy" />
          </SelectTrigger>
          <SelectContent>
            {KEEP_OPTIONS.map((opt) => (
              <SelectItem key={opt.value} value={opt.value}>
                <div className="flex flex-col">
                  <span>{opt.label}</span>
                  <span className="text-xs text-muted-foreground">
                    {opt.description}
                  </span>
                </div>
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      {/* Use all columns toggle */}
      <div className="flex items-center space-x-2">
        <Checkbox
          id="use-all"
          checked={useAllColumns}
          onCheckedChange={(checked) => handleUseAllColumns(checked as boolean)}
        />
        <label htmlFor="use-all" className="text-sm cursor-pointer">
          Consider all columns for uniqueness
        </label>
      </div>

      {/* Column selection (when not using all) */}
      {!useAllColumns && (
        <div className="space-y-2">
          <Label>Columns for Uniqueness</Label>
          <ScrollArea className="h-[150px] rounded-md border p-2">
            <div className="space-y-2">
              {columns.map((column) => (
                <div key={column} className="flex items-center space-x-2">
                  <Checkbox
                    id={`unique-${column}`}
                    checked={selectedColumns?.includes(column) ?? false}
                    onCheckedChange={(checked) =>
                      handleToggleColumn(column, checked as boolean)
                    }
                  />
                  <label
                    htmlFor={`unique-${column}`}
                    className="text-sm flex-1 cursor-pointer"
                  >
                    {column}
                  </label>
                </div>
              ))}
            </div>
          </ScrollArea>
          <p className="text-xs text-muted-foreground">
            {selectedColumns?.length || 0} columns selected
          </p>
        </div>
      )}
    </div>
  );
}
