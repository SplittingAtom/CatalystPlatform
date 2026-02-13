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

export function CandlestickConfig({
  schema,
  localConfig,
  updateConfig,
}: ChartConfigProps) {
  return (
    <>
      <div className="space-y-2">
        <Label className="text-xs">Date Field</Label>
        <Select
          value={localConfig.date_field || ""}
          onValueChange={(value) => updateConfig("date_field", value)}
        >
          <SelectTrigger className="h-9">
            <SelectValue placeholder="Select column" />
          </SelectTrigger>
          <SelectContent>
            {schema.date_columns.map((col) => (
              <SelectItem key={col} value={col}>{col}</SelectItem>
            ))}
            {schema.category_columns.map((col) => (
              <SelectItem key={col} value={col}>{col}</SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <div className="space-y-2">
        <Label className="text-xs">Open</Label>
        <Select
          value={localConfig.open_field || ""}
          onValueChange={(value) => updateConfig("open_field", value)}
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
        <Label className="text-xs">High</Label>
        <Select
          value={localConfig.high_field || ""}
          onValueChange={(value) => updateConfig("high_field", value)}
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
        <Label className="text-xs">Low</Label>
        <Select
          value={localConfig.low_field || ""}
          onValueChange={(value) => updateConfig("low_field", value)}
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
        <Label className="text-xs">Close</Label>
        <Select
          value={localConfig.close_field || ""}
          onValueChange={(value) => updateConfig("close_field", value)}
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
