"use client";

import { Label } from "@/components/ui/label";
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

export function KpiConfig({
  schema,
  localConfig,
  updateConfig,
}: ChartConfigProps) {
  return (
    <>
      <div className="space-y-2">
        <Label className="text-xs">Value Field</Label>
        <Select
          value={localConfig.value_field || ""}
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
        <Label className="text-xs">Comparison Field (optional)</Label>
        <Select
          value={localConfig.comparison_field || ""}
          onValueChange={(value) => updateConfig("comparison_field", value)}
        >
          <SelectTrigger className="h-9">
            <SelectValue placeholder="Select column" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="">None</SelectItem>
            {schema.numeric_columns.map((col) => (
              <SelectItem key={col} value={col}>{col}</SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
    </>
  );
}
