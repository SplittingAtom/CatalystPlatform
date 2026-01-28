"use client";

import { useCallback, useMemo, useState, useRef, useEffect } from "react";
import { useDroppable } from "@dnd-kit/core";
import GridLayout, { type LayoutItem, noCompactor } from "react-grid-layout";
import { Plus } from "lucide-react";
import { cn } from "@/lib/utils";
import { updateChart } from "@/lib/bi-api";
import { useDashboardEditor } from "../dashboard-editor-context";
import { EditorChartWidget } from "./editor-chart-widget";
import type { Chart, LayoutConfig } from "@/types/bi";

// Helper to keep charts ref current without triggering callback recreation
function useLatest<T>(value: T): React.MutableRefObject<T> {
  const ref = useRef(value);
  ref.current = value;
  return ref;
}

// Import react-grid-layout styles
import "react-grid-layout/css/styles.css";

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
// Resizable Chart Grid
// ============================================================================

interface ChartGridProps {
  charts: Chart[];
  containerWidth: number;
}

function ChartGrid({ charts, containerWidth }: ChartGridProps) {
  const { state, selectChart, dispatch } = useDashboardEditor();

  // Use ref to access current charts without adding to callback dependencies
  // This prevents infinite loops when layout changes trigger state updates
  const chartsRef = useLatest(charts);

  // Convert charts to react-grid-layout format
  const layout: LayoutItem[] = useMemo(() => {
    return charts.map((chart) => ({
      i: chart.id,
      x: chart.layout_config?.x ?? 0,
      y: chart.layout_config?.y ?? 0,
      w: chart.layout_config?.w ?? 6,
      h: chart.layout_config?.h ?? 4,
      minW: 3,
      minH: 2,
    }));
  }, [charts]);

  // Handle layout changes (drag or resize)
  // Uses chartsRef to avoid recreating callback when charts change
  const handleLayoutChange = useCallback(
    async (newLayout: readonly LayoutItem[]) => {
      const currentCharts = chartsRef.current;

      // Find charts that changed
      for (const item of newLayout) {
        const chart = currentCharts.find((c) => c.id === item.i);
        if (!chart) continue;

        const oldLayout = chart.layout_config;
        const hasChanged =
          oldLayout?.x !== item.x ||
          oldLayout?.y !== item.y ||
          oldLayout?.w !== item.w ||
          oldLayout?.h !== item.h;

        if (hasChanged) {
          const newLayoutConfig: LayoutConfig = {
            x: item.x,
            y: item.y,
            w: item.w,
            h: item.h,
          };

          // Update in state immediately for responsiveness
          dispatch({
            type: "UPDATE_CHART",
            payload: {
              chartId: chart.id,
              chart: { ...chart, layout_config: newLayoutConfig },
            },
          });

          // Persist to backend
          await updateChart(chart.id, { layout_config: newLayoutConfig });
        }
      }
    },
    [chartsRef, dispatch]
  );

  return (
    <GridLayout
      className="layout"
      width={containerWidth}
      layout={layout}
      gridConfig={{
        cols: 12,
        rowHeight: 80,
        margin: [16, 16],
        containerPadding: [16, 16],
      }}
      dragConfig={{
        enabled: true,
        handle: ".chart-drag-handle",
      }}
      resizeConfig={{
        enabled: true,
        handles: ["se", "sw", "ne", "nw", "e", "w", "n", "s"],
      }}
      compactor={noCompactor}
      onLayoutChange={handleLayoutChange}
    >
      {charts.map((chart) => (
        <div key={chart.id} className="h-full">
          <EditorChartWidget
            chart={chart}
            isSelected={state.selectedChartId === chart.id}
            data={state.chartData[chart.id]}
            schema={state.chartSchemas[chart.id]}
            error={state.chartErrors[chart.id]}
            isExecuting={state.executingCharts.has(chart.id)}
            onSelect={() => selectChart(chart.id)}
          />
        </div>
      ))}
    </GridLayout>
  );
}

// ============================================================================
// Bi Canvas
// ============================================================================

export function BiCanvas() {
  const { state } = useDashboardEditor();

  // Use ResizeObserver to track container width
  const containerRef = useCallback((node: HTMLDivElement | null) => {
    if (node) {
      // Store width in data attribute for initial render
      node.dataset.width = String(node.clientWidth);
    }
  }, []);

  return (
    <div ref={containerRef} className="h-full overflow-auto bg-background">
      <CanvasDropZone>
        {state.charts.length === 0 ? (
          <EmptyCanvasPlaceholder />
        ) : (
          <ResizableChartGridWrapper charts={state.charts} />
        )}
      </CanvasDropZone>
    </div>
  );
}

// ============================================================================
// Wrapper to handle container width
// ============================================================================

interface ResizableChartGridWrapperProps {
  charts: Chart[];
}

function ResizableChartGridWrapper({ charts }: ResizableChartGridWrapperProps) {
  const [containerWidth, setContainerWidth] = useState(1200);
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!containerRef.current) return;

    const resizeObserver = new ResizeObserver((entries) => {
      for (const entry of entries) {
        // Account for padding
        setContainerWidth(entry.contentRect.width);
      }
    });

    resizeObserver.observe(containerRef.current);
    // Initial width
    setContainerWidth(containerRef.current.clientWidth);

    return () => resizeObserver.disconnect();
  }, []);

  return (
    <div ref={containerRef} className="w-full">
      <ChartGrid charts={charts} containerWidth={containerWidth} />
    </div>
  );
}
