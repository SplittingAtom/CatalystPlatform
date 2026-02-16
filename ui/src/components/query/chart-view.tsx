"use client";

import { useMemo, useEffect, useRef } from "react";
import { AlertTriangle } from "lucide-react";
import { ChartRenderer } from "@/components/bi/charts/chart-renderer";
import { ChartOptionsPanel } from "./chart-options-panel";
import { useChartConfig } from "./hooks/use-chart-config";
import type { InlineChartConfig } from "./query-tab-types";

const MAX_CHART_ROWS = 5000;

interface ChartViewProps {
  data: Record<string, unknown[]>;
  schema: Array<{ name: string; type: string }>;
  initialConfig?: InlineChartConfig;
  onConfigChange?: (config: InlineChartConfig) => void;
}

export function ChartView({
  data,
  schema,
  initialConfig,
  onConfigChange,
}: ChartViewProps) {
  const config = useChartConfig({ schema, initialConfig });
  const prevConfigRef = useRef<string>("");

  // Propagate config changes to parent.
  // toInlineConfig is memoized with all config values as deps, so it's sufficient here.
  useEffect(() => {
    const inline = config.toInlineConfig();
    const serialized = JSON.stringify(inline);
    if (serialized !== prevConfigRef.current) {
      prevConfigRef.current = serialized;
      onConfigChange?.(inline);
    }
  }, [config.toInlineConfig, onConfigChange]);

  // Truncate data to MAX_CHART_ROWS
  const { chartData, isTruncated, rowCount } = useMemo(() => {
    const firstCol = schema[0]?.name;
    if (!firstCol || !data[firstCol]) {
      return { chartData: data, isTruncated: false, rowCount: 0 };
    }

    const total = data[firstCol].length;
    if (total <= MAX_CHART_ROWS) {
      return { chartData: data, isTruncated: false, rowCount: total };
    }

    const truncated: Record<string, unknown[]> = {};
    for (const col of schema) {
      const colData = data[col.name];
      if (colData) {
        truncated[col.name] = colData.slice(0, MAX_CHART_ROWS);
      }
    }
    return { chartData: truncated, isTruncated: true, rowCount: total };
  }, [data, schema]);

  // Sort data by x-axis column when sort is active
  const sortedData = useMemo(() => {
    if (config.xAxisSort === "none" || !config.xAxis) return chartData;

    const xCol = config.xAxis;
    const xValues = chartData[xCol];
    if (!xValues || xValues.length === 0) return chartData;

    // Build index array and sort by x-axis values
    const indices = Array.from({ length: xValues.length }, (_, i) => i);
    const ascending = config.xAxisSort === "asc";
    indices.sort((a, b) => {
      const va = xValues[a];
      const vb = xValues[b];
      if (va == null && vb == null) return 0;
      if (va == null) return 1;
      if (vb == null) return -1;
      if (va < vb) return ascending ? -1 : 1;
      if (va > vb) return ascending ? 1 : -1;
      return 0;
    });

    // Reorder all columns by sorted indices
    const sorted: Record<string, unknown[]> = {};
    for (const col of schema) {
      const colData = chartData[col.name];
      if (colData) {
        sorted[col.name] = indices.map((i) => colData[i]);
      }
    }
    return sorted;
  }, [chartData, config.xAxis, config.xAxisSort, schema]);

  const biConfig = config.toChartConfig();

  return (
    <div className="flex flex-1 min-h-0 overflow-hidden">
      {/* Chart area */}
      <div className="flex-1 flex flex-col min-w-0">
        {isTruncated && (
          <div className="flex items-center gap-2 px-3 py-1.5 bg-amber-500/10 border-b border-amber-500/20 text-amber-600 dark:text-amber-400 text-xs">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
            <span>
              Showing first {MAX_CHART_ROWS.toLocaleString()} of{" "}
              {rowCount.toLocaleString()} rows. Reduce your query for full chart accuracy.
            </span>
          </div>
        )}
        <div className="flex-1 min-h-[200px]">
          <ChartRenderer
            type={config.chartType}
            data={sortedData}
            schema={schema}
            config={biConfig}
          />
        </div>
      </div>

      {/* Options panel */}
      <ChartOptionsPanel
        chartType={config.chartType}
        onChartTypeChange={config.setChartType}
        xAxis={config.xAxis}
        onXAxisChange={config.setXAxis}
        xAxisSort={config.xAxisSort}
        onXAxisSortCycle={config.cycleXAxisSort}
        yAxis={config.yAxis}
        onAddYAxis={config.addYAxis}
        onRemoveYAxis={config.removeYAxis}
        onMoveYAxis={config.moveYAxis}
        seriesColors={config.seriesColors}
        onSeriesColorChange={config.setSeriesColor}
        showLegend={config.showLegend}
        onShowLegendChange={config.setShowLegend}
        smooth={config.smooth}
        onSmoothChange={config.setSmooth}
        stacked={config.stacked}
        onStackedChange={config.setStacked}
        valueField={config.valueField}
        onValueFieldChange={config.setValueField}
        numericColumns={config.numericColumns}
        dateColumns={config.dateColumns}
        categoricalColumns={config.categoricalColumns}
      />
    </div>
  );
}
