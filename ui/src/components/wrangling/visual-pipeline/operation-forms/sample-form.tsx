"use client";

/**
 * Sample Form
 * Configuration form for sample operation
 */

import { Label } from "@/components/ui/label";
import { Input } from "@/components/ui/input";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";

interface SampleFormProps {
  config: Record<string, unknown>;
  onChange: (config: Record<string, unknown>) => void;
  columns: string[];
  columnTypes: Record<string, string>;
}

export function SampleForm({ config, onChange }: SampleFormProps) {
  const n = config.n as number | undefined;
  const fraction = config.fraction as number | undefined;
  const seed = config.seed as number | undefined;
  const mode = n !== undefined ? "count" : "fraction";

  function handleModeChange(newMode: string) {
    if (newMode === "count") {
      onChange({ ...config, n: 100, fraction: undefined });
    } else {
      onChange({ ...config, n: undefined, fraction: 0.1 });
    }
  }

  function handleValueChange(value: string) {
    const parsed = parseFloat(value);
    if (!isNaN(parsed) && parsed > 0) {
      if (mode === "count") {
        onChange({ ...config, n: Math.floor(parsed) });
      } else if (parsed <= 1) {
        onChange({ ...config, fraction: parsed });
      }
    }
  }

  function handleSeedChange(value: string) {
    const parsed = parseInt(value, 10);
    if (value === "") {
      onChange({ ...config, seed: undefined });
    } else if (!isNaN(parsed)) {
      onChange({ ...config, seed: parsed });
    }
  }

  return (
    <div className="space-y-4">
      <div className="space-y-2">
        <Label>Sample Mode</Label>
        <RadioGroup value={mode} onValueChange={handleModeChange}>
          <div className="flex items-center space-x-2">
            <RadioGroupItem value="count" id="count" />
            <Label htmlFor="count" className="font-normal">Row Count</Label>
          </div>
          <div className="flex items-center space-x-2">
            <RadioGroupItem value="fraction" id="fraction" />
            <Label htmlFor="fraction" className="font-normal">Fraction (0-1)</Label>
          </div>
        </RadioGroup>
      </div>

      <div className="space-y-2">
        <Label>{mode === "count" ? "Number of Rows" : "Fraction"}</Label>
        <Input
          type="number"
          min={mode === "count" ? 1 : 0}
          max={mode === "fraction" ? 1 : undefined}
          step={mode === "fraction" ? 0.01 : 1}
          value={mode === "count" ? n || 100 : fraction || 0.1}
          onChange={(e) => handleValueChange(e.target.value)}
          className="w-full"
        />
        <p className="text-xs text-muted-foreground">
          {mode === "count"
            ? "Number of random rows to sample"
            : "Fraction of rows to sample (e.g., 0.1 for 10%)"}
        </p>
      </div>

      <div className="space-y-2">
        <Label>Random Seed (Optional)</Label>
        <Input
          type="number"
          value={seed ?? ""}
          onChange={(e) => handleSeedChange(e.target.value)}
          placeholder="Leave empty for random"
          className="w-full"
        />
        <p className="text-xs text-muted-foreground">
          Set a seed for reproducible sampling
        </p>
      </div>
    </div>
  );
}
