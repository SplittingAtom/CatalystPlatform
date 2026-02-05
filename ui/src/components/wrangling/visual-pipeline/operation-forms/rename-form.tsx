"use client";

/**
 * Rename Form
 * Configuration form for rename operation
 */

import { Plus, X, ArrowRight } from "lucide-react";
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

interface RenameFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
}

export function RenameForm({ config, onChange, columns, columnTypes }: RenameFormProps) {
  const mapping = (config.mapping as Record<string, string>) || {};
  const entries = Object.entries(mapping);

  function handleAddMapping() {
    const usedColumns = Object.keys(mapping);
    const availableColumns = columns.filter((c) => !usedColumns.includes(c));
    if (availableColumns.length === 0) return;

    const column = availableColumns[0];
    onChange({ ...config, mapping: { ...mapping, [column]: `${column}_new` } });
  }

  function handleRemoveMapping(oldName: string) {
    const newMapping = { ...mapping };
    delete newMapping[oldName];
    onChange({ ...config, mapping: newMapping });
  }

  function handleSourceChange(oldKey: string, newKey: string) {
    const newMapping: Record<string, string> = {};
    for (const [key, value] of Object.entries(mapping)) {
      if (key === oldKey) {
        newMapping[newKey] = value;
      } else {
        newMapping[key] = value;
      }
    }
    onChange({ ...config, mapping: newMapping });
  }

  function handleTargetChange(key: string, newValue: string) {
    onChange({ ...config, mapping: { ...mapping, [key]: newValue } });
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <Label>Column Renames</Label>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={handleAddMapping}
          disabled={entries.length >= columns.length}
        >
          <Plus className="h-3 w-3 mr-1" />
          Add
        </Button>
      </div>

      <div className="space-y-2">
        {entries.map(([oldName, newName]) => (
          <div key={oldName} className="flex items-center gap-2">
            {/* Source column */}
            <Select
              value={oldName}
              onValueChange={(val) => handleSourceChange(oldName, val)}
            >
              <SelectTrigger className="flex-1">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {columns.map((c) => (
                  <SelectItem
                    key={c}
                    value={c}
                    disabled={c !== oldName && Object.keys(mapping).includes(c)}
                  >
                    {c}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>

            <ArrowRight className="h-4 w-4 text-muted-foreground flex-shrink-0" />

            {/* New name */}
            <Input
              value={newName}
              onChange={(e) => handleTargetChange(oldName, e.target.value)}
              placeholder="New name"
              className="flex-1"
            />

            {/* Remove */}
            <Button
              type="button"
              variant="ghost"
              size="icon"
              className="h-8 w-8 text-muted-foreground hover:text-destructive"
              onClick={() => handleRemoveMapping(oldName)}
              aria-label="Remove rename mapping"
            >
              <X className="h-4 w-4" />
            </Button>
          </div>
        ))}

        {entries.length === 0 && (
          <p className="text-sm text-muted-foreground text-center py-4">
            Add columns to rename
          </p>
        )}
      </div>
    </div>
  );
}
