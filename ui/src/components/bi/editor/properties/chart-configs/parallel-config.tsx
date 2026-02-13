"use client";

import { Label } from "@/components/ui/label";
import { Checkbox } from "@/components/ui/checkbox";
import type { ChartConfig, ChartSchemaResponse } from "@/types/bi";

interface ChartConfigProps {
  schema: ChartSchemaResponse;
  localConfig: Partial<ChartConfig>;
  updateConfig: (key: keyof ChartConfig, value: unknown) => void;
  updateAxisConfig: (axis: "x_axis" | "y_axis", field: string, value: string) => void;
}

export function ParallelConfig({
  schema,
  localConfig,
  updateConfig,
}: ChartConfigProps) {
  return (
    <div className="space-y-2">
      <Label className="text-xs">Dimensions (select columns)</Label>
      <div className="space-y-1 max-h-48 overflow-auto border rounded-md p-2">
        {[...schema.numeric_columns, ...schema.category_columns].map((col) => (
          <div key={col} className="flex items-center gap-2">
            <Checkbox
              id={`parallel-${col}`}
              checked={localConfig.dimension_fields?.includes(col)}
              onCheckedChange={(checked) => {
                const current = localConfig.dimension_fields || [];
                if (checked) {
                  updateConfig("dimension_fields", [...current, col]);
                } else {
                  updateConfig("dimension_fields", current.filter((f) => f !== col));
                }
              }}
            />
            <label htmlFor={`parallel-${col}`} className="text-sm cursor-pointer">{col}</label>
          </div>
        ))}
      </div>
    </div>
  );
}
