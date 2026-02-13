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

export function SankeyConfig({
  schema,
  localConfig,
  updateConfig,
}: ChartConfigProps) {
  return (
    <>
      <div className="space-y-2">
        <Label className="text-xs">Source Node</Label>
        <Select
          value={localConfig.source_field || ""}
          onValueChange={(value) => updateConfig("source_field", value)}
        >
          <SelectTrigger className="h-9">
            <SelectValue placeholder="Select column" />
          </SelectTrigger>
          <SelectContent>
            {schema.category_columns.map((col) => (
              <SelectItem key={col} value={col}>{col}</SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <div className="space-y-2">
        <Label className="text-xs">Target Node</Label>
        <Select
          value={localConfig.target_field || ""}
          onValueChange={(value) => updateConfig("target_field", value)}
        >
          <SelectTrigger className="h-9">
            <SelectValue placeholder="Select column" />
          </SelectTrigger>
          <SelectContent>
            {schema.category_columns.map((col) => (
              <SelectItem key={col} value={col}>{col}</SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <div className="space-y-2">
        <Label className="text-xs">Link Value</Label>
        <Select
          value={localConfig.link_value_field || ""}
          onValueChange={(value) => updateConfig("link_value_field", value)}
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
