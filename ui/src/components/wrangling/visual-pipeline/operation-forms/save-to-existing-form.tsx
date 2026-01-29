"use client";

/**
 * Save to Existing Table Form
 * Configuration form for saving dataframe to existing Iceberg table
 */

import { Label } from "@/components/ui/label";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { CatalogPickerPopover } from "@/components/shared/catalog-picker-popover";

interface SaveToExistingFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
}

export function SaveToExistingForm({
  config,
  onChange,
}: SaveToExistingFormProps) {
  const target_table = (config.target_table as string) || "";
  const mode = (config.mode as string) || "append";

  function handleTableChange(value: string) {
    onChange({ ...config, target_table: value });
  }

  function handleModeChange(value: string) {
    onChange({ ...config, mode: value });
  }

  return (
    <div className="space-y-4">
      <div className="space-y-2">
        <Label>Target Table</Label>
        <div className="flex gap-2">
          <Input
            type="text"
            placeholder="catalog.namespace.table"
            value={target_table}
            onChange={(e) => handleTableChange(e.target.value)}
            className="flex-1"
          />
          <CatalogPickerPopover
            onSelect={handleTableChange}
            placeholder="Browse..."
          />
        </div>
        <p className="text-xs text-muted-foreground">
          Full table identifier (e.g., baseball.bronze.batting)
        </p>
      </div>

      <div className="space-y-2">
        <Label>Write Mode</Label>
        <Select value={mode} onValueChange={handleModeChange}>
          <SelectTrigger className="w-full">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="append">Append - Add rows to table</SelectItem>
            <SelectItem value="overwrite">Overwrite - Replace all data</SelectItem>
          </SelectContent>
        </Select>
        <p className="text-xs text-muted-foreground">
          {mode === "append"
            ? "Adds new rows to the existing table"
            : "Replaces all existing data in the table"}
        </p>
      </div>
    </div>
  );
}
