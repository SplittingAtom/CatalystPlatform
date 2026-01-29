"use client";

/**
 * Concat Form
 * Configuration form for concat operation
 */

import { useState } from "react";
import { Label } from "@/components/ui/label";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Plus, X } from "lucide-react";
import { CatalogPickerPopover } from "@/components/shared/catalog-picker-popover";
import { ConcatHow } from "../types";

interface ConcatFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
}

const CONCAT_MODES: { value: ConcatHow; label: string; description: string }[] = [
  { value: "vertical", label: "Vertical", description: "Stack rows (union)" },
  { value: "horizontal", label: "Horizontal", description: "Add columns (cbind)" },
  { value: "diagonal", label: "Diagonal", description: "Stack with different schemas" },
];

export function ConcatForm({ config, onChange }: ConcatFormProps) {
  const tables = (config.tables as string[]) || [];
  const how = (config.how as ConcatHow) || "vertical";
  const [newTable, setNewTable] = useState("");

  function handleAddTable() {
    if (newTable.trim()) {
      onChange({ ...config, tables: [...tables, newTable.trim()] });
      setNewTable("");
    }
  }

  function handleRemoveTable(index: number) {
    const newTables = tables.filter((_, i) => i !== index);
    onChange({ ...config, tables: newTables });
  }

  function handleKeyPress(e: React.KeyboardEvent) {
    if (e.key === "Enter") {
      e.preventDefault();
      handleAddTable();
    }
  }

  return (
    <div className="space-y-4">
      <div className="space-y-2">
        <Label>Concatenation Mode</Label>
        <Select
          value={how}
          onValueChange={(val) => onChange({ ...config, how: val })}
        >
          <SelectTrigger>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {CONCAT_MODES.map((mode) => (
              <SelectItem key={mode.value} value={mode.value}>
                <div className="flex flex-col">
                  <span>{mode.label}</span>
                  <span className="text-xs text-muted-foreground">
                    {mode.description}
                  </span>
                </div>
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      <div className="space-y-2">
        <Label>Tables to Concatenate</Label>
        <div className="flex gap-2">
          <Input
            type="text"
            placeholder="catalog.namespace.table"
            value={newTable}
            onChange={(e) => setNewTable(e.target.value)}
            onKeyPress={handleKeyPress}
            className="flex-1"
          />
          <CatalogPickerPopover
            onSelect={(id) => {
              onChange({ ...config, tables: [...tables, id] });
            }}
            placeholder="Browse..."
          />
          <Button
            type="button"
            size="sm"
            onClick={handleAddTable}
            disabled={!newTable.trim()}
          >
            <Plus className="h-4 w-4" />
          </Button>
        </div>
        <p className="text-xs text-muted-foreground">
          Add tables or views to concatenate with current dataframe
        </p>
      </div>

      {tables.length > 0 && (
        <div className="space-y-2">
          <Label className="text-xs">Tables ({tables.length})</Label>
          <div className="space-y-1 max-h-[200px] overflow-y-auto border rounded p-2">
            {tables.map((table, index) => (
              <div
                key={index}
                className="flex items-center justify-between p-2 rounded bg-muted/50 hover:bg-muted"
              >
                <span className="text-sm font-mono truncate flex-1">
                  {table}
                </span>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="h-6 w-6 p-0"
                  onClick={() => handleRemoveTable(index)}
                >
                  <X className="h-3 w-3" />
                </Button>
              </div>
            ))}
          </div>
        </div>
      )}

      {tables.length === 0 && (
        <div className="text-xs text-muted-foreground text-center p-4 border rounded">
          No tables added yet. Add at least one table to concatenate.
        </div>
      )}
    </div>
  );
}
