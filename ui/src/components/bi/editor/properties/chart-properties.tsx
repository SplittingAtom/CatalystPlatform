"use client";

import { useState, useEffect, useCallback } from "react";
import {
  BarChart3,
  Database,
  Eye,
  Loader2,
  Palette,
  RefreshCw,
  Settings2,
  X,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Checkbox } from "@/components/ui/checkbox";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Separator } from "@/components/ui/separator";
import { cn } from "@/lib/utils";
import { updateChart, executeChart, getChartSchema } from "@/lib/bi-api";
import { useDashboardEditor } from "../dashboard-editor-context";
import type { Chart, ChartConfig, ChartSchemaResponse } from "@/types/bi";

// ============================================================================
// Section Component
// ============================================================================

interface SectionProps {
  title: string;
  icon: React.ComponentType<{ className?: string }>;
  children: React.ReactNode;
}

function Section({ title, icon: Icon, children }: SectionProps) {
  return (
    <div className="space-y-3">
      <div className="flex items-center gap-2 text-sm font-medium">
        <Icon className="h-4 w-4 text-muted-foreground" />
        {title}
      </div>
      {children}
    </div>
  );
}

// ============================================================================
// Empty State
// ============================================================================

function EmptyState() {
  return (
    <div className="h-full flex flex-col items-center justify-center gap-3 p-6 text-center">
      <Settings2 className="h-10 w-10 text-muted-foreground" />
      <div>
        <h3 className="font-medium mb-1">No Chart Selected</h3>
        <p className="text-sm text-muted-foreground">
          Select a chart on the canvas to configure its properties
        </p>
      </div>
    </div>
  );
}

// ============================================================================
// Needs Data Source State
// ============================================================================

function NeedsDataSourceState() {
  return (
    <div className="h-full flex flex-col items-center justify-center gap-3 p-6 text-center">
      <Database className="h-10 w-10 text-muted-foreground" />
      <div>
        <h3 className="font-medium mb-1">No Data Source</h3>
        <p className="text-sm text-muted-foreground">
          Drop a saved SQL query onto this chart to populate it with data
        </p>
      </div>
    </div>
  );
}

// ============================================================================
// Chart Properties Panel
// ============================================================================

export function ChartPropertiesPanel() {
  const { state, dispatch, selectedChart, selectChart } = useDashboardEditor();
  const [localConfig, setLocalConfig] = useState<Partial<ChartConfig>>({});
  const [schema, setSchema] = useState<ChartSchemaResponse | null>(null);
  const [isLoadingSchema, setIsLoadingSchema] = useState(false);
  const [isSaving, setIsSaving] = useState(false);

  // Load schema when chart changes
  useEffect(() => {
    if (!selectedChart) {
      setSchema(null);
      setLocalConfig({});
      return;
    }

    // Check if chart has a data source
    const dataSource = selectedChart.data_source;
    const hasDataSource =
      dataSource?.type === "gist" ||
      (dataSource?.type === "sql" && !(dataSource as { sql?: string }).sql?.startsWith("--"));

    if (!hasDataSource) {
      setSchema(null);
      return;
    }

    // Load schema
    setIsLoadingSchema(true);
    getChartSchema(selectedChart.id).then((result) => {
      if (result.data) {
        setSchema(result.data);
        dispatch({
          type: "SET_CHART_SCHEMA",
          payload: { chartId: selectedChart.id, schema: result.data },
        });
      }
      setIsLoadingSchema(false);
    });

    // Initialize local config from chart
    setLocalConfig(selectedChart.chart_config || {});
  }, [selectedChart, dispatch]);

  // Save config changes
  const saveConfig = useCallback(async () => {
    if (!selectedChart) return;

    setIsSaving(true);

    const result = await updateChart(selectedChart.id, {
      chart_config: localConfig as ChartConfig,
    });

    if (result.data) {
      dispatch({ type: "UPDATE_CHART", payload: { chartId: selectedChart.id, chart: result.data } });

      // Execute to refresh data
      const execResult = await executeChart(selectedChart.id);
      if (execResult.data) {
        dispatch({
          type: "SET_CHART_DATA",
          payload: { chartId: selectedChart.id, data: execResult.data },
        });
      }
    }

    setIsSaving(false);
  }, [selectedChart, localConfig, dispatch]);

  // Update local config
  const updateConfig = useCallback(
    (key: keyof ChartConfig, value: unknown) => {
      setLocalConfig((prev) => ({ ...prev, [key]: value }));
    },
    []
  );

  // Update axis config
  const updateAxisConfig = useCallback(
    (axis: "x_axis" | "y_axis", field: string, value: string) => {
      setLocalConfig((prev) => ({
        ...prev,
        [axis]: { ...(prev[axis] || {}), [field]: value },
      }));
    },
    []
  );

  if (!selectedChart) {
    return (
      <div className="h-full border-l border-border bg-muted/30">
        <EmptyState />
      </div>
    );
  }

  // Check if chart has a data source
  const dataSource = selectedChart.data_source;
  const hasDataSource =
    dataSource?.type === "gist" ||
    (dataSource?.type === "sql" && !(dataSource as { sql?: string }).sql?.startsWith("--"));

  if (!hasDataSource) {
    return (
      <div className="h-full border-l border-border bg-muted/30">
        {/* Header */}
        <div className="px-4 py-3 border-b border-border flex items-center justify-between">
          <h3 className="text-sm font-semibold truncate">{selectedChart.name}</h3>
          <Button variant="ghost" size="icon" className="h-6 w-6" onClick={() => selectChart(null)}>
            <X className="h-4 w-4" />
          </Button>
        </div>
        <NeedsDataSourceState />
      </div>
    );
  }

  return (
    <div className="h-full flex flex-col border-l border-border bg-muted/30">
      {/* Header */}
      <div className="px-4 py-3 border-b border-border flex items-center justify-between">
        <h3 className="text-sm font-semibold truncate">{selectedChart.name}</h3>
        <Button variant="ghost" size="icon" className="h-6 w-6" onClick={() => selectChart(null)}>
          <X className="h-4 w-4" />
        </Button>
      </div>

      {/* Content */}
      <ScrollArea className="flex-1">
        <div className="p-4 space-y-6">
          {/* Data Source Info */}
          <Section title="Data Source" icon={Database}>
            <div className="p-3 rounded-md bg-muted/50 border">
              {dataSource?.type === "gist" && (
                <p className="text-sm truncate">
                  SQL Gist: {(dataSource as { gist_id?: string }).gist_id?.slice(0, 8)}...
                </p>
              )}
              {dataSource?.type === "sql" && (
                <p className="text-sm text-muted-foreground truncate">
                  {(dataSource as { sql?: string }).sql?.slice(0, 50)}...
                </p>
              )}
            </div>
          </Section>

          <Separator />

          {/* Chart-specific Configuration */}
          <Section title="Data Mapping" icon={BarChart3}>
            {isLoadingSchema ? (
              <div className="flex items-center justify-center py-4">
                <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
              </div>
            ) : schema ? (
              <div className="space-y-4">
                {/* Standard X/Y Axes for basic charts */}
                {["bar", "line", "area", "scatter", "waterfall"].includes(selectedChart.chart_type) && (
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
                  </>
                )}

                {/* Multi-series for bar/line */}
                {(selectedChart.chart_type === "bar" || selectedChart.chart_type === "line") &&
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

                {/* Pie/Donut: name + value */}
                {["pie", "donut"].includes(selectedChart.chart_type) && (
                  <>
                    <div className="space-y-2">
                      <Label className="text-xs">Name Field (Slices)</Label>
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
                        </SelectContent>
                      </Select>
                    </div>
                    <div className="space-y-2">
                      <Label className="text-xs">Value Field</Label>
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
                  </>
                )}

                {/* Heatmap: x-category, y-category, value */}
                {selectedChart.chart_type === "heatmap" && (
                  <>
                    <div className="space-y-2">
                      <Label className="text-xs">X Category</Label>
                      <Select
                        value={localConfig.x_category_field || localConfig.x_axis?.field || ""}
                        onValueChange={(value) => updateConfig("x_category_field", value)}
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
                      <Label className="text-xs">Y Category</Label>
                      <Select
                        value={localConfig.y_category_field || localConfig.y_axis?.field || ""}
                        onValueChange={(value) => updateConfig("y_category_field", value)}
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
                      <Label className="text-xs">Heat Value</Label>
                      <Select
                        value={localConfig.heat_value_field || ""}
                        onValueChange={(value) => updateConfig("heat_value_field", value)}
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
                )}

                {/* Funnel: name + value */}
                {selectedChart.chart_type === "funnel" && (
                  <>
                    <div className="space-y-2">
                      <Label className="text-xs">Stage Name</Label>
                      <Select
                        value={localConfig.name_field || localConfig.x_axis?.field || ""}
                        onValueChange={(value) => updateConfig("name_field", value)}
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
                      <Label className="text-xs">Value</Label>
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
                  </>
                )}

                {/* Radar: category + multiple numeric columns */}
                {selectedChart.chart_type === "radar" && (
                  <>
                    <div className="space-y-2">
                      <Label className="text-xs">Series Name</Label>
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
                        </SelectContent>
                      </Select>
                    </div>
                    <div className="space-y-2">
                      <Label className="text-xs">Dimensions (select multiple)</Label>
                      <div className="space-y-1 max-h-40 overflow-auto border rounded-md p-2">
                        {schema.numeric_columns.map((col) => (
                          <div key={col} className="flex items-center gap-2">
                            <Checkbox
                              id={`radar-${col}`}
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
                            <label htmlFor={`radar-${col}`} className="text-sm cursor-pointer">{col}</label>
                          </div>
                        ))}
                      </div>
                    </div>
                  </>
                )}

                {/* Boxplot: category + values */}
                {selectedChart.chart_type === "boxplot" && (
                  <>
                    <div className="space-y-2">
                      <Label className="text-xs">Category</Label>
                      <Select
                        value={localConfig.category_field || localConfig.x_axis?.field || ""}
                        onValueChange={(value) => updateConfig("category_field", value)}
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
                      <Label className="text-xs">Values</Label>
                      <Select
                        value={localConfig.values_field || localConfig.y_axis?.field || ""}
                        onValueChange={(value) => updateConfig("values_field", value)}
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
                )}

                {/* Sankey: source, target, value */}
                {selectedChart.chart_type === "sankey" && (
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
                )}

                {/* Sunburst: hierarchy fields + value */}
                {selectedChart.chart_type === "sunburst" && (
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
                )}

                {/* Candlestick: date, OHLC */}
                {selectedChart.chart_type === "candlestick" && (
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
                )}

                {/* Parallel: dimension fields */}
                {selectedChart.chart_type === "parallel" && (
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
                )}

                {/* Calendar: date + value */}
                {selectedChart.chart_type === "calendar" && (
                  <>
                    <div className="space-y-2">
                      <Label className="text-xs">Date Field</Label>
                      <Select
                        value={localConfig.calendar_date_field || ""}
                        onValueChange={(value) => updateConfig("calendar_date_field", value)}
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
                      <Label className="text-xs">Value Field</Label>
                      <Select
                        value={localConfig.calendar_value_field || ""}
                        onValueChange={(value) => updateConfig("calendar_value_field", value)}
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
                )}

                {/* Gauge: value field */}
                {selectedChart.chart_type === "gauge" && (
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
                )}

                {/* KPI: value + comparison */}
                {selectedChart.chart_type === "kpi" && (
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
                )}

                {/* Treemap: hierarchy + value */}
                {selectedChart.chart_type === "treemap" && (
                  <>
                    <div className="space-y-2">
                      <Label className="text-xs">Name Field</Label>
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
                        </SelectContent>
                      </Select>
                    </div>
                    <div className="space-y-2">
                      <Label className="text-xs">Value Field</Label>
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
                  </>
                )}

                {/* Table: all columns */}
                {selectedChart.chart_type === "table" && (
                  <p className="text-sm text-muted-foreground">
                    Table displays all columns from the data source.
                  </p>
                )}
              </div>
            ) : (
              <p className="text-sm text-muted-foreground">Unable to load schema</p>
            )}
          </Section>

          <Separator />

          {/* Appearance */}
          <Section title="Appearance" icon={Eye}>
            <div className="space-y-4">
              {/* Title */}
              <div className="space-y-2">
                <Label className="text-xs">Chart Title</Label>
                <Input
                  value={localConfig.title || ""}
                  onChange={(e) => updateConfig("title", e.target.value)}
                  placeholder={selectedChart.name}
                  className="h-9"
                />
              </div>

              {/* Show Legend */}
              <div className="flex items-center justify-between">
                <Label className="text-xs">Show Legend</Label>
                <Switch
                  checked={localConfig.show_legend ?? true}
                  onCheckedChange={(checked) => updateConfig("show_legend", checked)}
                />
              </div>

              {/* Stacked (for bar) */}
              {selectedChart.chart_type === "bar" && (
                <div className="flex items-center justify-between">
                  <Label className="text-xs">Stacked</Label>
                  <Switch
                    checked={localConfig.stacked ?? false}
                    onCheckedChange={(checked) => updateConfig("stacked", checked)}
                  />
                </div>
              )}

              {/* Smooth (for line) */}
              {selectedChart.chart_type === "line" && (
                <div className="flex items-center justify-between">
                  <Label className="text-xs">Smooth Lines</Label>
                  <Switch
                    checked={localConfig.smooth ?? false}
                    onCheckedChange={(checked) => updateConfig("smooth", checked)}
                  />
                </div>
              )}
            </div>
          </Section>
        </div>
      </ScrollArea>

      {/* Footer - Apply Button */}
      <div className="p-4 border-t border-border">
        <Button className="w-full" onClick={saveConfig} disabled={isSaving}>
          {isSaving && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
          Apply Changes
        </Button>
      </div>
    </div>
  );
}
