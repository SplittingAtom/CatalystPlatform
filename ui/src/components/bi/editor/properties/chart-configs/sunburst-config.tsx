"use client";

import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Checkbox } from "@/components/ui/checkbox";
import type { ChartConfig, ChartSchemaResponse } from "@/types/bi";

interface ChartConfigProps {
  schema: ChartSchemaResponse;
  localConfig: Partial<ChartConfig>;
  updateConfig: (key: keyof ChartConfig, value: unknown) => void;
  updateAxisConfig: (axis: "x_axis" | "y_axis", field: string, value: string) => void;
}

export function SunburstConfig({
  schema,
  localConfig,
  updateConfig,
}: ChartConfigProps) {
  return (
    <>
      <div className="space-y-2">
        <Label className="text-xs">Hierarchy Levels (select in order)</Label>
        <div className="space-y-1 max-h-40 overflow-auto border rounded-md p-2">
          {schema.category_columns.map((col) => (
            <div key={col} className="flex items-center gap-2">
              <Checkbox
                id={`hier-${col}`}
                checked={localConfig.hierarchy_fields?.includes(col)}
                onCheckedChange={(checked) => {
                  const current = localConfig.hierarchy_fields || [];
                  if (checked) {
                    updateConfig("hierarchy_fields", [...current, col]);
                  } else {
                    updateConfig("hierarchy_fields", current.filter((f) => f !== col));
                  }
                }}
              />
              <label htmlFor={`hier-${col}`} className="text-sm cursor-pointer">{col}</label>
            </div>
          ))}
        </div>
      </div>
      <div className="space-y-2">
        <Label className="text-xs">Value Field</Label>
        <Select
          value={localConfig.series?.[0]?.field || ""}
          onValueChange={(value) => updateConfig("series", [{ field: value }])}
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
    </>
  );
}
