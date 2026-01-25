"use client";

/**
 * Arithmetic Form
 * Configuration form for arithmetic expression operation
 */

import { Label } from "@/components/ui/label";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Info } from "lucide-react";

interface ArithmeticFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
}

export function ArithmeticForm({ config, onChange, columns }: ArithmeticFormProps) {
  const expression = (config.expression as string) || "";
  const output_column = (config.output_column as string) || "";

  return (
    <div className="space-y-4">
      <Alert>
        <Info className="h-4 w-4" />
        <AlertDescription className="text-xs">
          Create computed columns using arithmetic expressions with Polars syntax
        </AlertDescription>
      </Alert>

      <div className="space-y-2">
        <Label>Expression</Label>
        <Textarea
          placeholder='pl.col("price") * 1.1 + pl.col("tax")'
          value={expression}
          onChange={(e) => onChange({ ...config, expression: e.target.value })}
          className="w-full font-mono text-sm"
          rows={4}
        />
        <p className="text-xs text-muted-foreground">
          Polars arithmetic expression
        </p>
      </div>

      <div className="space-y-2">
        <Label>Output Column Name</Label>
        <Input
          type="text"
          placeholder="result"
          value={output_column}
          onChange={(e) => onChange({ ...config, output_column: e.target.value })}
          className="w-full"
        />
        <p className="text-xs text-muted-foreground">
          Name for the computed column (required)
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
        <code className="block bg-muted p-1 rounded">pl.col("quantity") * pl.col("price")</code>
        <code className="block bg-muted p-1 rounded">pl.col("total") - pl.col("discount")</code>
        <code className="block bg-muted p-1 rounded">(pl.col("a") + pl.col("b")) / 2</code>
      </div>
    </div>
  );
}
