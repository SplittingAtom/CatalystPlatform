"use client";

import { useEffect, useRef, useMemo } from "react";
import { useTheme } from "next-themes";
import { echarts, type EChartsInstance } from "@/lib/echarts";
import { getThemeOptions } from "@/lib/echarts/themes";
import { buildChartOptions } from "./option-builders";
import type { ChartType, ChartConfig } from "@/types/bi";
import {
  BarChart3,
  LineChart,
  PieChart,
  Activity,
  Gauge,
  Hash,
  Table,
  Grid3X3,
  Circle,
} from "lucide-react";

interface ChartRendererProps {
  type: ChartType;
  data: Record<string, unknown[]>;
  schema: Array<{ name: string; type: string }>;
  config: ChartConfig;
}

/**
 * ECharts-based chart renderer
 */
export function ChartRenderer({ type, data, schema, config }: ChartRendererProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<EChartsInstance | null>(null);
  const { resolvedTheme } = useTheme();

  // Get summary stats
  const stats = useMemo(() => {
    const columns = Object.keys(data);
    const rowCount = columns.length > 0 ? (data[columns[0]] as unknown[]).length : 0;
    return { columns, rowCount };
  }, [data]);

  // Get theme options
  const themeOptions = useMemo(() => {
    return getThemeOptions(resolvedTheme || "light");
  }, [resolvedTheme]);

  // Initialize and update chart
  useEffect(() => {
    if (!containerRef.current) return;

    // Skip ECharts for KPI and Table types
    if (type === "kpi" || type === "table") return;

    // Initialize chart if not exists
    if (!chartRef.current) {
      chartRef.current = echarts.init(containerRef.current);
    }

    // Build options
    const options = buildChartOptions(
      type,
      { data, schema },
      config,
      themeOptions
    );

    // Set options
    chartRef.current.setOption(options, true);

    // Handle resize
    const handleResize = () => {
      chartRef.current?.resize();
    };

    window.addEventListener("resize", handleResize);

    // Cleanup
    return () => {
      window.removeEventListener("resize", handleResize);
    };
  }, [type, data, schema, config, themeOptions]);

  // Dispose chart on unmount
  useEffect(() => {
    return () => {
      if (chartRef.current) {
        chartRef.current.dispose();
        chartRef.current = null;
      }
    };
  }, []);

  // Handle resize when container size changes
  useEffect(() => {
    if (!containerRef.current || !chartRef.current) return;

    const resizeObserver = new ResizeObserver(() => {
      chartRef.current?.resize();
    });

    resizeObserver.observe(containerRef.current);

    return () => {
      resizeObserver.disconnect();
    };
  }, []);

  // For KPI type, show the actual value
  if (type === "kpi") {
    const valueField = config.value_field || stats.columns[0];
    const value = valueField && data[valueField] ? data[valueField][0] : "N/A";
    const comparisonField = config.comparison_field;
    const comparisonValue = comparisonField && data[comparisonField] ? data[comparisonField][0] : null;

    // Format number with locale
    const formatValue = (v: unknown) => {
      if (typeof v === "number") {
        return v.toLocaleString(undefined, {
          maximumFractionDigits: 2,
        });
      }
      return String(v);
    };

    // Determine trend color
    const getTrendColor = () => {
      if (config.trend_direction === "up") return "text-green-500";
      if (config.trend_direction === "down") return "text-red-500";
      return "text-muted-foreground";
    };

    return (
      <div className="h-full flex flex-col items-center justify-center">
        <div className="text-3xl font-bold tabular-nums">
          {formatValue(value)}
        </div>
        {config.title && (
          <div className="text-sm text-muted-foreground mt-1">{config.title}</div>
        )}
        {comparisonValue !== null && (
          <div className={`text-sm mt-1 ${getTrendColor()}`}>
            {config.trend_direction === "up" && "↑ "}
            {config.trend_direction === "down" && "↓ "}
            {formatValue(comparisonValue)}
          </div>
        )}
      </div>
    );
  }

  // For table type, show data table
  if (type === "table") {
    return (
      <div className="h-full overflow-auto">
        <table className="w-full text-sm">
          <thead className="sticky top-0 bg-background">
            <tr className="border-b">
              {stats.columns.map((col) => (
                <th key={col} className="text-left p-2 font-medium">
                  {col}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {Array.from({ length: stats.rowCount }).map((_, i) => (
              <tr key={i} className="border-b last:border-0 hover:bg-muted/50">
                {stats.columns.map((col) => (
                  <td key={col} className="p-2 truncate max-w-[200px]">
                    {formatCellValue(data[col]?.[i])}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  }

  // For all other types, render ECharts container
  return (
    <div ref={containerRef} className="w-full h-full min-h-[200px]" />
  );
}

/**
 * Format cell value for display
 */
function formatCellValue(value: unknown): string {
  if (value === null || value === undefined) {
    return "";
  }
  if (typeof value === "number") {
    return value.toLocaleString(undefined, {
      maximumFractionDigits: 4,
    });
  }
  if (typeof value === "boolean") {
    return value ? "Yes" : "No";
  }
  return String(value);
}
