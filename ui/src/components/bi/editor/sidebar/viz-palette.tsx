"use client";

import { useState } from "react";
import { useDraggable } from "@dnd-kit/core";
import {
  BarChart3,
  LineChart,
  AreaChart,
  PieChart,
  Gauge,
  Table2,
  Hash,
  ScatterChart,
  Grid3X3,
  // Statistical chart icons
  Grid2X2,
  Filter,
  Radar,
  TrendingUp,
  BoxSelect,
  // Advanced chart icons
  GitBranch,
  Sun,
  CandlestickChart,
  Columns3,
  CalendarDays,
  Lock,
  ChevronRight,
} from "lucide-react";
import { cn } from "@/lib/utils";
import type { ChartType, DraggedVisualization } from "@/types/bi";
import { useAdvancedChartsFlag } from "@/components/bi/hooks/use-advanced-charts-flag";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";

// ============================================================================
// Visualization Types Configuration
// ============================================================================

interface VizTypeConfig {
  type: ChartType;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
  description: string;
}

// Basic Charts - Always available
const BASIC_CHARTS: VizTypeConfig[] = [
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
  {
    type: "area",
    label: "Area Chart",
    icon: AreaChart,
    description: "Show cumulative trends",
  },
  {
    type: "pie",
    label: "Pie Chart",
    icon: PieChart,
    description: "Show proportions of a whole",
  },
  {
    type: "donut",
    label: "Donut Chart",
    icon: PieChart,
    description: "Pie chart with center cutout",
  },
  {
    type: "scatter",
    label: "Scatter Plot",
    icon: ScatterChart,
    description: "Show correlation between variables",
  },
  {
    type: "gauge",
    label: "Gauge",
    icon: Gauge,
    description: "Show progress toward a goal",
  },
  {
    type: "kpi",
    label: "KPI Card",
    icon: Hash,
    description: "Display a key metric",
  },
  {
    type: "treemap",
    label: "Treemap",
    icon: Grid3X3,
    description: "Show hierarchical data",
  },
  {
    type: "table",
    label: "Data Table",
    icon: Table2,
    description: "Display tabular data",
  },
];

// Statistical Charts - Always available
const STATISTICAL_CHARTS: VizTypeConfig[] = [
  {
    type: "heatmap",
    label: "Heatmap",
    icon: Grid2X2,
    description: "Show intensity across two dimensions",
  },
  {
    type: "funnel",
    label: "Funnel",
    icon: Filter,
    description: "Show progressive reduction",
  },
  {
    type: "radar",
    label: "Radar",
    icon: Radar,
    description: "Compare multiple variables",
  },
  {
    type: "waterfall",
    label: "Waterfall",
    icon: TrendingUp,
    description: "Show cumulative effect of values",
  },
  {
    type: "boxplot",
    label: "Box Plot",
    icon: BoxSelect,
    description: "Show distribution statistics",
  },
];

// Advanced Charts - Requires bi_advanced_charts flag
const ADVANCED_CHARTS: VizTypeConfig[] = [
  {
    type: "sankey",
    label: "Sankey",
    icon: GitBranch,
    description: "Show flow between nodes",
  },
  {
    type: "sunburst",
    label: "Sunburst",
    icon: Sun,
    description: "Show hierarchical data radially",
  },
  {
    type: "candlestick",
    label: "Candlestick",
    icon: CandlestickChart,
    description: "Show OHLC financial data",
  },
  {
    type: "parallel",
    label: "Parallel Coords",
    icon: Columns3,
    description: "Compare multivariate data",
  },
  {
    type: "calendar",
    label: "Calendar",
    icon: CalendarDays,
    description: "Show values across dates",
  },
];

// ============================================================================
// Collapsible Section
// ============================================================================

interface CollapsibleSectionProps {
  title: string;
  count: number;
  locked?: boolean;
  defaultOpen?: boolean;
  children: React.ReactNode;
}

function CollapsibleSection({
  title,
  count,
  locked,
  defaultOpen = false,
  children,
}: CollapsibleSectionProps) {
  const [isOpen, setIsOpen] = useState(defaultOpen);

  return (
    <Collapsible open={isOpen} onOpenChange={setIsOpen}>
      <CollapsibleTrigger className="flex items-center gap-2 w-full py-2 px-1 hover:bg-accent/50 rounded-md transition-colors">
        <ChevronRight
          className={cn(
            "h-4 w-4 text-muted-foreground transition-transform",
            isOpen && "rotate-90"
          )}
        />
        <span className="text-xs font-semibold text-muted-foreground uppercase tracking-wider flex-1 text-left">
          {title}
        </span>
        <span className="text-xs text-muted-foreground tabular-nums">
          {count}
        </span>
        {locked && <Lock className="h-3 w-3 text-muted-foreground" />}
      </CollapsibleTrigger>
      <CollapsibleContent className="pt-2">
        {children}
      </CollapsibleContent>
    </Collapsible>
  );
}

// ============================================================================
// Draggable Viz Card
// ============================================================================

interface VizCardProps {
  config: VizTypeConfig;
  disabled?: boolean;
}

function VizCard({ config, disabled }: VizCardProps) {
  const dragData: DraggedVisualization = {
    type: "visualization",
    chartType: config.type,
  };

  const { attributes, listeners, setNodeRef, isDragging, transform } = useDraggable({
    id: `viz-${config.type}`,
    data: dragData,
    disabled,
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
      {...(disabled ? {} : listeners)}
      {...(disabled ? {} : attributes)}
      style={style}
      title={config.description}
      className={cn(
        "flex flex-col items-center justify-center gap-1 p-2 rounded-lg border bg-card text-center",
        disabled
          ? "opacity-50 cursor-not-allowed"
          : "cursor-grab hover:bg-accent hover:border-accent-foreground/20 transition-colors active:cursor-grabbing",
        isDragging && "opacity-50 ring-2 ring-primary"
      )}
    >
      <div className="p-1.5 rounded-md bg-muted">
        <Icon className="h-4 w-4 text-muted-foreground" />
      </div>
      <span className="text-xs font-medium truncate w-full">{config.label}</span>
    </div>
  );
}

// ============================================================================
// Locked Section Placeholder
// ============================================================================

function LockedSection() {
  return (
    <div className="p-4 rounded-lg border border-dashed bg-muted/30 text-center">
      <Lock className="h-5 w-5 mx-auto mb-2 text-muted-foreground" />
      <p className="text-xs text-muted-foreground">
        Advanced charts require the <strong>bi_advanced_charts</strong> feature flag.
      </p>
    </div>
  );
}

// ============================================================================
// Viz Palette
// ============================================================================

export function VizPalette() {
  const { enabled: advancedEnabled, loading } = useAdvancedChartsFlag();

  return (
    <div className="space-y-2">
      {/* Basic Charts Section */}
      <CollapsibleSection title="Basic" count={BASIC_CHARTS.length}>
        <div className="grid grid-cols-3 gap-1.5">
          {BASIC_CHARTS.map((config) => (
            <VizCard key={config.type} config={config} />
          ))}
        </div>
      </CollapsibleSection>

      {/* Statistical Charts Section */}
      <CollapsibleSection title="Statistical" count={STATISTICAL_CHARTS.length}>
        <div className="grid grid-cols-3 gap-1.5">
          {STATISTICAL_CHARTS.map((config) => (
            <VizCard key={config.type} config={config} />
          ))}
        </div>
      </CollapsibleSection>

      {/* Advanced Charts Section */}
      <CollapsibleSection
        title="Advanced"
        count={ADVANCED_CHARTS.length}
        locked={!advancedEnabled && !loading}
      >
        {advancedEnabled ? (
          <div className="grid grid-cols-3 gap-1.5">
            {ADVANCED_CHARTS.map((config) => (
              <VizCard key={config.type} config={config} />
            ))}
          </div>
        ) : loading ? (
          <div className="grid grid-cols-3 gap-1.5">
            {ADVANCED_CHARTS.map((config) => (
              <VizCard key={config.type} config={config} disabled />
            ))}
          </div>
        ) : (
          <LockedSection />
        )}
      </CollapsibleSection>
    </div>
  );
}
