"use client";

import { BarChart3, LineChart, PieChart, Grid3x3, X, ArrowUp, ArrowDown, ArrowUpDown, ArrowUpAZ, ArrowDownAZ } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import type { InlineChartType, XAxisSort } from "./query-tab-types";

interface ClassifiedColumn {
  name: string;
  type: string;
  category: "numeric" | "date" | "categorical";
}

interface ChartOptionsPanelProps {
  chartType: InlineChartType;
  onChartTypeChange: (type: InlineChartType) => void;
  xAxis: string | null;
  onXAxisChange: (field: string | null) => void;
  xAxisSort: XAxisSort;
  onXAxisSortCycle: () => void;
  yAxis: string[];
  onAddYAxis: (field: string) => void;
  onRemoveYAxis: (field: string) => void;
  onMoveYAxis: (field: string, direction: "up" | "down") => void;
  seriesColors: Record<string, string>;
  onSeriesColorChange: (field: string, color: string) => void;
  showLegend: boolean;
  onShowLegendChange: (v: boolean) => void;
  smooth: boolean;
  onSmoothChange: (v: boolean) => void;
  stacked: boolean;
  onStackedChange: (v: boolean) => void;
  valueField: string | null;
  onValueFieldChange: (field: string | null) => void;
  numericColumns: ClassifiedColumn[];
  dateColumns: ClassifiedColumn[];
  categoricalColumns: ClassifiedColumn[];
}

const CHART_TYPES: Array<{ type: InlineChartType; icon: typeof BarChart3; label: string }> = [
  { type: "bar", icon: BarChart3, label: "Bar" },
  { type: "line", icon: LineChart, label: "Line" },
  { type: "pie", icon: PieChart, label: "Pie" },
  { type: "heatmap", icon: Grid3x3, label: "Heat" },
];

const PRESET_COLORS = [
  "#5470c6", "#91cc75", "#fac858", "#ee6666", "#73c0de",
  "#3ba272", "#fc8452", "#9a60b4", "#ea7ccc", "#7aa2f7",
  "#9ece6a", "#e0af68", "#f7768e", "#7dcfff", "#bb9af7",
  "#ff9e64",
];

const SORT_LABELS: Record<XAxisSort, string> = {
  none: "Unsorted",
  asc: "Ascending",
  desc: "Descending",
};

function SortIcon({ sort }: { sort: XAxisSort }) {
  if (sort === "asc") return <ArrowUpAZ className="h-3.5 w-3.5" />;
  if (sort === "desc") return <ArrowDownAZ className="h-3.5 w-3.5" />;
  return <ArrowUpDown className="h-3.5 w-3.5" />;
}

function ColorSwatch({
  color,
  field,
  onChange,
}: {
  color: string;
  field: string;
  onChange: (field: string, color: string) => void;
}) {
  return (
    <Popover>
      <PopoverTrigger asChild>
        <button
          className="h-4 w-4 rounded border border-border shrink-0 cursor-pointer hover:ring-1 hover:ring-primary/50"
          style={{ backgroundColor: color }}
          title="Change color"
        />
      </PopoverTrigger>
      <PopoverContent className="w-auto p-2" side="left" align="start">
        <div className="grid grid-cols-8 gap-1">
          {PRESET_COLORS.map((c) => (
            <button
              key={c}
              className={`h-5 w-5 rounded cursor-pointer hover:ring-2 hover:ring-primary/50 ${c === color ? "ring-2 ring-primary" : ""}`}
              style={{ backgroundColor: c }}
              onClick={() => onChange(field, c)}
            />
          ))}
        </div>
        <div className="mt-2 flex items-center gap-1.5">
          <Label className="text-xs text-muted-foreground">Custom</Label>
          <input
            type="color"
            value={color}
            onChange={(e) => onChange(field, e.target.value)}
            className="h-6 w-8 rounded border-0 cursor-pointer p-0 bg-transparent"
          />
        </div>
      </PopoverContent>
    </Popover>
  );
}

export function ChartOptionsPanel({
  chartType,
  onChartTypeChange,
  xAxis,
  onXAxisChange,
  xAxisSort,
  onXAxisSortCycle,
  yAxis,
  onAddYAxis,
  onRemoveYAxis,
  onMoveYAxis,
  seriesColors,
  onSeriesColorChange,
  showLegend,
  onShowLegendChange,
  smooth,
  onSmoothChange,
  stacked,
  onStackedChange,
  valueField,
  onValueFieldChange,
  numericColumns,
  dateColumns,
  categoricalColumns,
}: ChartOptionsPanelProps) {
  const isPie = chartType === "pie";
  const isLine = chartType === "line";
  const isHeatmap = chartType === "heatmap";
  const isBarOrLine = chartType === "bar" || chartType === "line";

  // All columns not yet selected for Y axis, grouped by type
  const selectedSet = new Set(yAxis);
  const availableNumeric = numericColumns.filter((c) => !selectedSet.has(c.name));
  const availableDate = dateColumns.filter((c) => !selectedSet.has(c.name));
  const availableCategorical = categoricalColumns.filter((c) => !selectedSet.has(c.name));
  const hasAvailableColumns = availableNumeric.length > 0 || availableDate.length > 0 || availableCategorical.length > 0;

  // Default color for a series at a given index (from theme palette)
  function getSeriesColor(field: string, index: number): string {
    return seriesColors[field] || PRESET_COLORS[index % PRESET_COLORS.length];
  }

  return (
    <div className="w-[260px] shrink-0 border-l bg-card overflow-y-auto">
      <div className="p-4 space-y-6">
        {/* Chart Type */}
        <div className="space-y-2">
          <Label className="text-xs font-medium text-muted-foreground uppercase tracking-wider">
            Chart Type
          </Label>
          <div className="flex gap-1">
            {CHART_TYPES.map(({ type, icon: Icon, label }) => (
              <Button
                key={type}
                variant={chartType === type ? "secondary" : "ghost"}
                size="sm"
                className="flex-1 gap-1"
                onClick={() => onChartTypeChange(type)}
              >
                <Icon className="h-4 w-4" />
                {label}
              </Button>
            ))}
          </div>
        </div>

        {/* Data Mapping */}
        <div className="space-y-3">
          <Label className="text-xs font-medium text-muted-foreground uppercase tracking-wider">
            Data Mapping
          </Label>

          {/* X-Axis */}
          <div className="space-y-1">
            <Label className="text-xs">{isPie ? "Labels" : "X-Axis"}</Label>
            <div className="flex gap-1">
              <Select
                value={xAxis ?? ""}
                onValueChange={(v) => onXAxisChange(v || null)}
              >
                <SelectTrigger className="h-8 text-xs flex-1">
                  <SelectValue placeholder="Select column" />
                </SelectTrigger>
                <SelectContent>
                  {dateColumns.length > 0 && (
                    <SelectGroup>
                      <SelectLabel className="text-xs">Date</SelectLabel>
                      {dateColumns.map((col) => (
                        <SelectItem key={col.name} value={col.name} className="text-xs">
                          {col.name}
                        </SelectItem>
                      ))}
                    </SelectGroup>
                  )}
                  {categoricalColumns.length > 0 && (
                    <SelectGroup>
                      <SelectLabel className="text-xs">Categorical</SelectLabel>
                      {categoricalColumns.map((col) => (
                        <SelectItem key={col.name} value={col.name} className="text-xs">
                          {col.name}
                        </SelectItem>
                      ))}
                    </SelectGroup>
                  )}
                  {numericColumns.length > 0 && (
                    <SelectGroup>
                      <SelectLabel className="text-xs">Numeric</SelectLabel>
                      {numericColumns.map((col) => (
                        <SelectItem key={col.name} value={col.name} className="text-xs">
                          {col.name}
                        </SelectItem>
                      ))}
                    </SelectGroup>
                  )}
                </SelectContent>
              </Select>
              <TooltipProvider>
                <Tooltip>
                  <TooltipTrigger asChild>
                    <Button
                      variant={xAxisSort !== "none" ? "secondary" : "ghost"}
                      size="icon"
                      className="h-8 w-8 shrink-0"
                      onClick={onXAxisSortCycle}
                    >
                      <SortIcon sort={xAxisSort} />
                    </Button>
                  </TooltipTrigger>
                  <TooltipContent side="left">
                    <p className="text-xs">Sort: {SORT_LABELS[xAxisSort]}</p>
                  </TooltipContent>
                </Tooltip>
              </TooltipProvider>
            </div>
          </div>

          {/* Y-Axis / Value */}
          <div className="space-y-1">
            <Label className="text-xs">{isPie ? "Value" : "Y-Axis"}</Label>
            {isPie || isHeatmap ? (
              <Select
                value={yAxis[0] ?? ""}
                onValueChange={(v) => {
                  if (yAxis.length > 0) onRemoveYAxis(yAxis[0]);
                  if (v) onAddYAxis(v);
                }}
              >
                <SelectTrigger className="h-8 text-xs">
                  <SelectValue placeholder={isHeatmap ? "Select category column" : "Select numeric column"} />
                </SelectTrigger>
                <SelectContent>
                  {isHeatmap ? (
                    <>
                      {categoricalColumns.filter((c) => c.name !== xAxis).length > 0 && (
                        <SelectGroup>
                          <SelectLabel className="text-xs">Categorical</SelectLabel>
                          {categoricalColumns.filter((c) => c.name !== xAxis).map((col) => (
                            <SelectItem key={col.name} value={col.name} className="text-xs">
                              {col.name}
                            </SelectItem>
                          ))}
                        </SelectGroup>
                      )}
                      {dateColumns.filter((c) => c.name !== xAxis).length > 0 && (
                        <SelectGroup>
                          <SelectLabel className="text-xs">Date</SelectLabel>
                          {dateColumns.filter((c) => c.name !== xAxis).map((col) => (
                            <SelectItem key={col.name} value={col.name} className="text-xs">
                              {col.name}
                            </SelectItem>
                          ))}
                        </SelectGroup>
                      )}
                    </>
                  ) : (
                    numericColumns.map((col) => (
                      <SelectItem key={col.name} value={col.name} className="text-xs">
                        {col.name}
                      </SelectItem>
                    ))
                  )}
                </SelectContent>
              </Select>
            ) : (
              <div className="space-y-1">
                {yAxis.map((field, idx) => (
                  <div
                    key={field}
                    className="flex items-center gap-1 px-2 py-1 bg-muted rounded text-xs"
                  >
                    <ColorSwatch
                      color={getSeriesColor(field, idx)}
                      field={field}
                      onChange={onSeriesColorChange}
                    />
                    <span className="flex-1 truncate ml-1">{field}</span>
                    <button
                      onClick={() => onMoveYAxis(field, "up")}
                      disabled={idx === 0}
                      className="text-muted-foreground hover:text-foreground shrink-0 disabled:opacity-30 disabled:cursor-default"
                      title="Move up (stacks lower)"
                    >
                      <ArrowUp className="h-3 w-3" />
                    </button>
                    <button
                      onClick={() => onMoveYAxis(field, "down")}
                      disabled={idx === yAxis.length - 1}
                      className="text-muted-foreground hover:text-foreground shrink-0 disabled:opacity-30 disabled:cursor-default"
                      title="Move down (stacks higher)"
                    >
                      <ArrowDown className="h-3 w-3" />
                    </button>
                    <button
                      onClick={() => onRemoveYAxis(field)}
                      className="text-muted-foreground hover:text-foreground shrink-0"
                      title="Remove"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </div>
                ))}
                <Select
                  value=""
                  onValueChange={(v) => { if (v) onAddYAxis(v); }}
                  disabled={!hasAvailableColumns}
                >
                  <SelectTrigger className="h-8 text-xs">
                    <SelectValue placeholder={hasAvailableColumns ? "Add series..." : "All columns selected"} />
                  </SelectTrigger>
                  <SelectContent>
                    {availableNumeric.length > 0 && (
                      <SelectGroup>
                        <SelectLabel className="text-xs">Numeric</SelectLabel>
                        {availableNumeric.map((col) => (
                          <SelectItem key={col.name} value={col.name} className="text-xs">
                            {col.name}
                          </SelectItem>
                        ))}
                      </SelectGroup>
                    )}
                    {availableDate.length > 0 && (
                      <SelectGroup>
                        <SelectLabel className="text-xs">Date</SelectLabel>
                        {availableDate.map((col) => (
                          <SelectItem key={col.name} value={col.name} className="text-xs">
                            {col.name}
                          </SelectItem>
                        ))}
                      </SelectGroup>
                    )}
                    {availableCategorical.length > 0 && (
                      <SelectGroup>
                        <SelectLabel className="text-xs">Categorical</SelectLabel>
                        {availableCategorical.map((col) => (
                          <SelectItem key={col.name} value={col.name} className="text-xs">
                            {col.name}
                          </SelectItem>
                        ))}
                      </SelectGroup>
                    )}
                  </SelectContent>
                </Select>
              </div>
            )}
          </div>

          {/* Heat Value (heatmap only) */}
          {isHeatmap && (
            <div className="space-y-1">
              <Label className="text-xs">Value</Label>
              <Select
                value={valueField ?? undefined}
                onValueChange={(v) => onValueFieldChange(v || null)}
              >
                <SelectTrigger className="h-8 text-xs">
                  <SelectValue placeholder="Select numeric column" />
                </SelectTrigger>
                <SelectContent>
                  {numericColumns.map((col) => (
                    <SelectItem key={col.name} value={col.name} className="text-xs">
                      {col.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          )}
        </div>

        {/* Appearance */}
        <div className="space-y-3">
          <Label className="text-xs font-medium text-muted-foreground uppercase tracking-wider">
            Appearance
          </Label>

          <div className="flex items-center justify-between">
            <Label className="text-xs">Show Legend</Label>
            <Switch
              checked={showLegend}
              onCheckedChange={onShowLegendChange}
            />
          </div>

          {isLine && (
            <div className="flex items-center justify-between">
              <Label className="text-xs">Smooth Lines</Label>
              <Switch
                checked={smooth}
                onCheckedChange={onSmoothChange}
              />
            </div>
          )}

          {isBarOrLine && (
            <div className="flex items-center justify-between">
              <Label className="text-xs">Stacked</Label>
              <Switch
                checked={stacked}
                onCheckedChange={onStackedChange}
              />
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
