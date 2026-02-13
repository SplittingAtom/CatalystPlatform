"use client";

import { Label } from "@/components/ui/label";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import type { ChartConfig, ChartSchemaResponse } from "@/types/bi";

interface ChartConfigProps {
  schema: ChartSchemaResponse;
  localConfig: Partial<ChartConfig>;
  updateConfig: (key: keyof ChartConfig, value: unknown) => void;
  updateAxisConfig: (axis: "x_axis" | "y_axis", field: string, value: string) => void;
}

export function GaugeConfig({
  schema,
  localConfig,
  updateConfig,
}: ChartConfigProps) {
  return (
    <>
      <div className="space-y-2">
        <Label className="text-xs">Value Field</Label>
        <Select
          value={localConfig.value_field || localConfig.y_axis?.field || ""}
          onValueChange={(value) => updateConfig("value_field", value)}
        >
          <SelectTrigger className="h-9">
            <SelectValue placeholder="Select column" />
          </SelectTrigger>
          <SelectContent>
            {schema.numeric_columns.map((col) => (
              <SelectItem key={col} value={col}>{col}</SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <div className="space-y-2">
        <Label className="text-xs">Min Value</Label>
        <Input
          type="number"
          value={localConfig.min_value ?? 0}
          onChange={(e) => updateConfig("min_value", parseFloat(e.target.value) || 0)}
          className="h-9"
        />
      </div>
      <div className="space-y-2">
        <Label className="text-xs">Max Value</Label>
        <Input
          type="number"
          value={localConfig.max_value ?? 100}
          onChange={(e) => updateConfig("max_value", parseFloat(e.target.value) || 100)}
          className="h-9"
        />
      </div>
    </>
  );
}
