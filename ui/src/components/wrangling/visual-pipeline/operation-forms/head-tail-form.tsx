"use client";

/**
 * Head/Tail Form
 * Configuration form for head and tail operations
 */

import { Label } from "@/components/ui/label";
import { Input } from "@/components/ui/input";

interface HeadTailFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
  operationType: "head" | "tail";
}

export function HeadTailForm({
  config,
  onChange,
  operationType,
}: HeadTailFormProps) {
  const n = (config.n as number) || 10;

  function handleInputChange(value: string) {
    const parsed = parseInt(value, 10);
    if (!isNaN(parsed) && parsed > 0) {
      onChange({ ...config, n: parsed });
    }
  }

  return (
    <div className="space-y-4">
      <div className="space-y-2">
        <Label>
          Number of Rows ({operationType === "head" ? "from start" : "from end"})
        </Label>
        <Input
          type="number"
          min={1}
          value={n}
          onChange={(e) => handleInputChange(e.target.value)}
          className="w-full"
        />
        <p className="text-xs text-muted-foreground">
          Returns the {operationType === "head" ? "first" : "last"} {n} row
          {n !== 1 ? "s" : ""} from the data
        </p>
      </div>
    </div>
  );
}
