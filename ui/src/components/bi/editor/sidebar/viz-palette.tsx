"use client";

import { useDraggable } from "@dnd-kit/core";
import { BarChart3, LineChart, AreaChart, PieChart, Gauge, Table2, Hash, ScatterChart, Grid3X3 } from "lucide-react";
import { cn } from "@/lib/utils";
import type { ChartType, DraggedVisualization } from "@/types/bi";

// ============================================================================
// Visualization Types Configuration
// ============================================================================

interface VizTypeConfig {
  type: ChartType;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
  description: string;
}

const VISUALIZATION_TYPES: VizTypeConfig[] = [
  {
    type: "bar",
    label: "Bar Chart",
    icon: BarChart3,
    description: "Compare values across categories",
  },
  {
    type: "line",
    label: "Line Chart",
    icon: LineChart,
    description: "Show trends over time",
  },
  // Phase 2 chart types (commented out for now)
  // {
  //   type: "area",
  //   label: "Area Chart",
  //   icon: AreaChart,
  //   description: "Show cumulative trends",
  // },
  // {
  //   type: "pie",
  //   label: "Pie Chart",
  //   icon: PieChart,
  //   description: "Show proportions of a whole",
  // },
  // {
  //   type: "kpi",
  //   label: "KPI Card",
  //   icon: Hash,
  //   description: "Display a key metric",
  // },
  // {
  //   type: "gauge",
  //   label: "Gauge",
  //   icon: Gauge,
  //   description: "Show progress toward a goal",
  // },
  // {
  //   type: "table",
  //   label: "Data Table",
  //   icon: Table2,
  //   description: "Display tabular data",
  // },
  // {
  //   type: "scatter",
  //   label: "Scatter Plot",
  //   icon: ScatterChart,
  //   description: "Show correlation between variables",
  // },
  // {
  //   type: "treemap",
  //   label: "Treemap",
  //   icon: Grid3X3,
  //   description: "Show hierarchical data",
  // },
];

// ============================================================================
// Draggable Viz Card
// ============================================================================

interface VizCardProps {
  config: VizTypeConfig;
}

function VizCard({ config }: VizCardProps) {
  const dragData: DraggedVisualization = {
    type: "visualization",
    chartType: config.type,
  };

  const { attributes, listeners, setNodeRef, isDragging, transform } = useDraggable({
    id: `viz-${config.type}`,
    data: dragData,
  });

  const Icon = config.icon;

  const style = transform
    ? {
        transform: `translate3d(${transform.x}px, ${transform.y}px, 0)`,
      }
    : undefined;

  return (
    <div
      ref={setNodeRef}
      {...listeners}
      {...attributes}
      style={style}
      className={cn(
        "flex items-center gap-3 p-3 rounded-lg border bg-card cursor-grab",
        "hover:bg-accent hover:border-accent-foreground/20 transition-colors",
        "active:cursor-grabbing",
        isDragging && "opacity-50 ring-2 ring-primary"
      )}
    >
      <div className="flex-shrink-0 p-2 rounded-md bg-muted">
        <Icon className="h-4 w-4 text-muted-foreground" />
      </div>
      <div className="min-w-0 flex-1">
        <div className="font-medium text-sm truncate">{config.label}</div>
        <div className="text-xs text-muted-foreground truncate">{config.description}</div>
      </div>
    </div>
  );
}

// ============================================================================
// Viz Palette
// ============================================================================

export function VizPalette() {
  return (
    <div className="space-y-2">
      {VISUALIZATION_TYPES.map((config) => (
        <VizCard key={config.type} config={config} />
      ))}
    </div>
  );
}
