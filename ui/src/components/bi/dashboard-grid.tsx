"use client";

import type { Chart, ChartExecuteResponse } from "@/types/bi";
import { ChartWidget } from "./charts/chart-widget";

interface DashboardGridProps {
  charts: Chart[];
  chartData: Record<string, ChartExecuteResponse>;
  onEditChart: (chartId: string) => void;
  onRefresh: () => void;
  columns?: number;
  rowHeight?: number;
}

/**
 * Dashboard grid using CSS Grid for chart layout.
 * Charts are positioned based on their layout_config (x, y, w, h).
 */
export function DashboardGrid({
  charts,
  chartData,
  onEditChart,
  onRefresh,
  columns = 12,
  rowHeight = 80,
}: DashboardGridProps) {
  return (
    <div
      className="grid gap-4"
      style={{
        gridTemplateColumns: `repeat(${columns}, 1fr)`,
        gridAutoRows: `${rowHeight}px`,
      }}
    >
      {charts.map((chart) => {
        const layout = chart.layout_config || { x: 0, y: 0, w: 6, h: 4 };
        return (
          <div
            key={chart.id}
            style={{
              gridColumn: `span ${layout.w}`,
              gridRow: `span ${layout.h}`,
            }}
          >
            <ChartWidget
              chart={chart}
              data={chartData[chart.id]}
              onEdit={() => onEditChart(chart.id)}
              onRefresh={onRefresh}
            />
          </div>
        );
      })}
    </div>
  );
}
