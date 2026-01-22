"use client";

import { useDroppable } from "@dnd-kit/core";
import { Plus } from "lucide-react";
import { cn } from "@/lib/utils";
import { useDashboardEditor } from "../dashboard-editor-context";
import { EditorChartWidget } from "./editor-chart-widget";
import type { Chart } from "@/types/bi";

// ============================================================================
// Empty Canvas Placeholder
// ============================================================================

function EmptyCanvasPlaceholder() {
  return (
    <div className="h-full flex flex-col items-center justify-center gap-4 text-center p-8">
      <div className="w-16 h-16 rounded-full bg-muted flex items-center justify-center">
        <Plus className="h-8 w-8 text-muted-foreground" />
      </div>
      <div>
        <h3 className="font-semibold mb-1">Start Building Your Dashboard</h3>
        <p className="text-sm text-muted-foreground max-w-md">
          Drag a visualization from the left panel and drop it here to create a chart.
          Then drop a saved SQL query onto the chart to populate it with data.
        </p>
      </div>
    </div>
  );
}

// ============================================================================
// Canvas Drop Zone
// ============================================================================

interface CanvasDropZoneProps {
  children: React.ReactNode;
}

function CanvasDropZone({ children }: CanvasDropZoneProps) {
  const { isOver, setNodeRef } = useDroppable({
    id: "canvas-drop-zone",
    data: { type: "canvas" },
  });

  return (
    <div
      ref={setNodeRef}
      className={cn(
        "h-full w-full transition-colors rounded-lg",
        isOver && "bg-primary/5 ring-2 ring-primary/30 ring-dashed"
      )}
    >
      {children}
    </div>
  );
}

// ============================================================================
// Chart Grid
// ============================================================================

interface ChartGridProps {
  charts: Chart[];
}

function ChartGrid({ charts }: ChartGridProps) {
  const { state, selectChart } = useDashboardEditor();

  return (
    <div className="grid grid-cols-12 gap-4 auto-rows-[80px] p-4">
      {charts.map((chart) => (
        <EditorChartWidget
          key={chart.id}
          chart={chart}
          isSelected={state.selectedChartId === chart.id}
          data={state.chartData[chart.id]}
          schema={state.chartSchemas[chart.id]}
          error={state.chartErrors[chart.id]}
          isExecuting={state.executingCharts.has(chart.id)}
          onSelect={() => selectChart(chart.id)}
        />
      ))}
    </div>
  );
}

// ============================================================================
// Bi Canvas
// ============================================================================

export function BiCanvas() {
  const { state } = useDashboardEditor();

  return (
    <div className="h-full overflow-auto bg-background">
      <CanvasDropZone>
        {state.charts.length === 0 ? (
          <EmptyCanvasPlaceholder />
        ) : (
          <ChartGrid charts={state.charts} />
        )}
      </CanvasDropZone>
    </div>
  );
}
