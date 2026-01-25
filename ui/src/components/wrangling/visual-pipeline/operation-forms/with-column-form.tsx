"use client";

/**
 * With Column Form
 * Configuration form for with_column operation (add or modify column with expression)
 */

import { Label } from "@/components/ui/label";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Info } from "lucide-react";

interface WithColumnFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
}

export function WithColumnForm({ config, onChange, columns }: WithColumnFormProps) {
  const name = (config.name as string) || "";
  const expression = (config.expression as string) || "";

  return (
    <div className="space-y-4">
      <Alert>
        <Info className="h-4 w-4" />
        <AlertDescription className="text-xs">
          Add a new column or modify an existing one using Polars expressions
        </AlertDescription>
      </Alert>

      <div className="space-y-2">
        <Label>Column Name</Label>
        <Input
          type="text"
          placeholder="new_column"
          value={name}
          onChange={(e) => onChange({ ...config, name: e.target.value })}
          className="w-full"
        />
        <p className="text-xs text-muted-foreground">
          Name of the column to create or modify
        </p>
      </div>

      <div className="space-y-2">
        <Label>Expression</Label>
        <Textarea
          placeholder='pl.col("price") * 1.1'
          value={expression}
          onChange={(e) => onChange({ ...config, expression: e.target.value })}
          className="w-full font-mono text-sm"
          rows={4}
        />
        <p className="text-xs text-muted-foreground">
          Polars expression to compute the column value
        </p>
      </div>

      <div className="space-y-2">
        <Label className="text-xs font-semibold">Available Columns</Label>
        <div className="text-xs text-muted-foreground space-y-1 max-h-32 overflow-y-auto border rounded p-2">
          {columns.map((col) => (
            <div key={col} className="font-mono">
              pl.col("{col}")
            </div>
          ))}
        </div>
      </div>

      <div className="space-y-1 text-xs text-muted-foreground">
        <p className="font-semibold">Examples:</p>
        <code className="block bg-muted p-1 rounded">pl.col("price") * 1.1</code>
        <code className="block bg-muted p-1 rounded">pl.col("first_name") + " " + pl.col("last_name")</code>
        <code className="block bg-muted p-1 rounded">pl.when(pl.col("age") &gt; 18).then(pl.lit("adult")).otherwise(pl.lit("minor"))</code>
      </div>
    </div>
  );
}
