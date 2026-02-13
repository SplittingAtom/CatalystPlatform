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

interface BarLineConfigProps extends ChartConfigProps {
  chartType: string;
}

export function BarLineConfig({
  schema,
  localConfig,
  updateConfig,
  updateAxisConfig,
  chartType,
}: BarLineConfigProps) {
  return (
    <>
      <div className="space-y-2">
        <Label className="text-xs">X-Axis (Category)</Label>
        <Select
          value={localConfig.x_axis?.field || ""}
          onValueChange={(value) => updateAxisConfig("x_axis", "field", value)}
        >
          <SelectTrigger className="h-9">
            <SelectValue placeholder="Select column" />
          </SelectTrigger>
          <SelectContent>
            {schema.category_columns.map((col) => (
              <SelectItem key={col} value={col}>{col}</SelectItem>
            ))}
            {schema.date_columns.map((col) => (
              <SelectItem key={col} value={col}>{col}</SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <div className="space-y-2">
        <Label className="text-xs">Y-Axis (Values)</Label>
        <Select
          value={localConfig.y_axis?.field || ""}
          onValueChange={(value) => updateAxisConfig("y_axis", "field", value)}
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

      {/* Multi-series for bar/line */}
      {(chartType === "bar" || chartType === "line") &&
        schema.numeric_columns.length > 1 && (
          <div className="space-y-2">
            <Label className="text-xs">Additional Series</Label>
            <div className="space-y-1 max-h-32 overflow-auto">
              {schema.numeric_columns
                .filter((col) => col !== localConfig.y_axis?.field)
                .map((col) => (
                  <div key={col} className="flex items-center gap-2">
                    <Checkbox
                      id={`series-${col}`}
                      checked={localConfig.series?.some((s) => s.field === col)}
                      onCheckedChange={(checked) => {
                        const currentSeries = localConfig.series || [];
                        if (checked) {
                          updateConfig("series", [...currentSeries, { field: col }]);
                        } else {
                          updateConfig("series", currentSeries.filter((s) => s.field !== col));
                        }
                      }}
                    />
                    <label htmlFor={`series-${col}`} className="text-sm cursor-pointer">{col}</label>
                  </div>
                ))}
            </div>
          </div>
        )}
    </>
  );
}
