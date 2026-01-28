"use client";

/**
 * Save to New Table Form
 * Configuration form for saving dataframe to new Iceberg table
 */

import { Label } from "@/components/ui/label";
import { Input } from "@/components/ui/input";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Info } from "lucide-react";

interface SaveToNewFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
}

export function SaveToNewForm({
  config,
  onChange,
}: SaveToNewFormProps) {
  const target_table = (config.target_table as string) || "";

  function handleTableChange(value: string) {
    onChange({ ...config, target_table: value });
  }

  // Validate table name format
  const isValidFormat = target_table === "" || /^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$/.test(target_table);

  return (
    <div className="space-y-4">
      <Alert>
        <Info className="h-4 w-4" />
        <AlertDescription className="text-xs">
          This will create a new Iceberg table. The table must not already exist.
        </AlertDescription>
      </Alert>

      <div className="space-y-2">
        <Label>Target Table</Label>
        <Input
          type="text"
          placeholder="catalog.namespace.table"
          value={target_table}
          onChange={(e) => handleTableChange(e.target.value)}
          className={`w-full ${!isValidFormat ? "border-destructive" : ""}`}
        />
        <p className="text-xs text-muted-foreground">
          Full table identifier (e.g., baseball.bronze.new_table)
        </p>
        {!isValidFormat && (
          <p className="text-xs text-destructive">
            Table name must be lowercase, start with a letter, and follow the format: catalog.namespace.table
          </p>
        )}
      </div>

      <div className="space-y-2">
        <Label>Naming Requirements</Label>
        <ul className="text-xs text-muted-foreground space-y-1 list-disc list-inside">
          <li>Must be lowercase</li>
          <li>Start with a letter</li>
          <li>Use only letters, numbers, and underscores</li>
          <li>Format: catalog.namespace.table</li>
        </ul>
      </div>
    </div>
  );
}
