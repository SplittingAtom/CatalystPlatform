"use client";

import { useState } from "react";
import { useDroppable } from "@dnd-kit/core";
import {
  AlertCircle,
  BarChart3,
  Database,
  Download,
  Edit,
  GripVertical,
  LineChart,
  Loader2,
  MoreVertical,
  RefreshCw,
  Settings,
  Trash2,
} from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { cn } from "@/lib/utils";
import { deleteChart, executeChart } from "@/lib/bi-api";
import { useDashboardEditor } from "../dashboard-editor-context";
import { ChartRenderer } from "../../charts/chart-renderer";
import type { Chart, ChartExecuteResponse, ChartSchemaResponse, ChartWidgetState, DrillClickEvent } from "@/types/bi";

// ============================================================================
// Helpers
// ============================================================================

function getChartIcon(chartType: string) {
  switch (chartType) {
    case "bar":
      return BarChart3;
    case "line":
      return LineChart;
    default:
      return BarChart3;
  }
}

function getChartWidgetState(chart: Chart): ChartWidgetState {
  const dataSource = chart.data_source;

  // Check if data source is configured
  if (!dataSource) return "empty";

  const sourceType = dataSource.type;

  // SQL data source without actual SQL
  if (sourceType === "sql") {
    const sql = (dataSource as { sql?: string }).sql || "";
    if (!sql || sql.startsWith("--")) {
      return "empty"; // Placeholder SQL
    }
  }

  // Gist data source
  if (sourceType === "gist") {
    const gistId = (dataSource as { gist_id?: string }).gist_id;
    if (!gistId) return "empty";
  }

  // Check if chart config has required mappings based on chart type
  const config = chart.chart_config;
  const chartType = chart.chart_type;

  // Chart-type-specific configuration checks
  switch (chartType) {
    case "funnel":
      // Funnel needs name_field and value_field
      if (!config?.name_field || !config?.value_field) {
        return "pending";
      }
      break;
    case "heatmap":
      // Heatmap needs x_category_field, y_category_field, heat_value_field
      if (!config?.x_category_field || !config?.y_category_field || !config?.heat_value_field) {
        return "pending";
      }
      break;
    case "radar":
      // Radar needs series with indicators
      if (!config?.series?.length) {
        return "pending";
      }
      break;
    case "sankey":
      // Sankey needs source_field, target_field, link_value_field
      if (!config?.source_field || !config?.target_field || !config?.link_value_field) {
        return "pending";
      }
      break;
    case "sunburst":
      // Sunburst needs hierarchy_fields and value_field
      if (!config?.hierarchy_fields?.length || !config?.value_field) {
        return "pending";
      }
      break;
    case "candlestick":
      // Candlestick needs OHLC fields
      if (!config?.date_field || !config?.open_field || !config?.high_field || !config?.low_field || !config?.close_field) {
        return "pending";
      }
      break;
    case "parallel":
      // Parallel needs dimension_fields
      if (!config?.dimension_fields?.length) {
        return "pending";
      }
      break;
    case "calendar":
      // Calendar needs date and value fields
      if (!config?.calendar_date_field || !config?.calendar_value_field) {
        return "pending";
      }
      break;
    case "boxplot":
      // Boxplot needs category and values fields
      if (!config?.category_field || !config?.values_field) {
        return "pending";
      }
      break;
    case "gauge":
      // Gauge needs value_field
      if (!config?.value_field) {
        return "pending";
      }
      break;
    case "kpi":
      // KPI needs value_field
      if (!config?.value_field) {
        return "pending";
      }
      break;
    case "treemap":
      // Treemap needs value_field (name auto-detected)
      if (!config?.value_field && !config?.y_axis?.field) {
        return "pending";
      }
      break;
    case "pie":
    case "donut":
      // Pie/donut use x_axis for labels, y_axis for values
      if (!config?.x_axis?.field || !config?.y_axis?.field) {
        return "pending";
      }
      break;
    case "table":
      // Table doesn't need specific config, just data
      break;
    default:
      // Standard charts (bar, line, area, scatter, waterfall) need x and y axis
      if (!config?.x_axis?.field || !config?.y_axis?.field) {
        return "pending";
      }
  }

  return "configured";
}

// ============================================================================
// Empty State
// ============================================================================

interface EmptyStateProps {
  chartType: string;
  isDropTarget: boolean;
}

function EmptyState({ chartType, isDropTarget }: EmptyStateProps) {
  const ChartIcon = getChartIcon(chartType);

  return (
    <div
      className={cn(
        "h-full flex flex-col items-center justify-center gap-2 p-4 rounded-md border-2 border-dashed transition-colors",
        isDropTarget ? "border-primary bg-primary/5" : "border-muted-foreground/30"
      )}
    >
      <div className="flex items-center gap-2">
        <ChartIcon className="h-5 w-5 text-muted-foreground" />
        <Database className="h-4 w-4 text-muted-foreground animate-bounce" />
      </div>
      <p className="text-xs text-muted-foreground text-center">
        {isDropTarget ? "Drop to attach SQL" : "Drop a saved SQL query here"}
      </p>
    </div>
  );
}

// ============================================================================
// Pending State (has data, needs config)
// ============================================================================

interface PendingStateProps {
  gistTitle?: string;
}

function PendingState({ gistTitle }: PendingStateProps) {
  return (
    <div className="h-full flex flex-col items-center justify-center gap-2 p-4">
      <Settings className="h-6 w-6 text-amber-500" />
      <div className="text-center">
        {gistTitle && (
          <p className="text-xs font-medium text-foreground mb-1">SQL: {gistTitle}</p>
        )}
        <p className="text-xs text-muted-foreground">
          Configure chart axes in the properties panel
        </p>
      </div>
    </div>
  );
}

// ============================================================================
// Error State
// ============================================================================

interface ErrorStateProps {
  error: string;
}

function ErrorState({ error }: ErrorStateProps) {
  return (
    <div className="h-full flex flex-col items-center justify-center gap-2 p-4">
      <AlertCircle className="h-6 w-6 text-destructive" />
      <p className="text-xs text-destructive text-center line-clamp-3">{error}</p>
    </div>
  );
}

// ============================================================================
// Editor Chart Widget
// ============================================================================

interface EditorChartWidgetProps {
  chart: Chart;
  isSelected: boolean;
  data?: ChartExecuteResponse;
  schema?: ChartSchemaResponse;
  error?: string;
  isExecuting: boolean;
  onSelect: () => void;
}

export function EditorChartWidget({
  chart,
  isSelected,
  data,
  schema,
  error,
  isExecuting,
  onSelect,
}: EditorChartWidgetProps) {
  const { dispatch, handleDrillClick } = useDashboardEditor();

  // Handle drill click on chart element
  const onDrillClick = (event: DrillClickEvent) => {
    handleDrillClick(chart.id, event);
  };
  const [showDeleteDialog, setShowDeleteDialog] = useState(false);
  const [isDeleting, setIsDeleting] = useState(false);
  const [isRefreshing, setIsRefreshing] = useState(false);

  // Make this widget a drop target for gists
  const { isOver, setNodeRef } = useDroppable({
    id: `chart-${chart.id}`,
    data: { type: "chart", chartId: chart.id },
  });

  const widgetState = getChartWidgetState(chart);
  const ChartIcon = getChartIcon(chart.chart_type);

  // Get gist title if using gist data source
  const gistTitle =
    chart.data_source?.type === "gist"
      ? (chart.data_source as { gist_title?: string }).gist_title
      : undefined;

  const handleRefresh = async () => {
    setIsRefreshing(true);
    const result = await executeChart(chart.id);
    if (result.data) {
      dispatch({ type: "SET_CHART_DATA", payload: { chartId: chart.id, data: result.data } });
    } else if (result.error) {
      dispatch({ type: "SET_CHART_ERROR", payload: { chartId: chart.id, error: result.error } });
    }
    setIsRefreshing(false);
  };

  const handleDelete = async () => {
    setIsDeleting(true);
    const result = await deleteChart(chart.id);
    if (!result.error) {
      dispatch({ type: "DELETE_CHART", payload: chart.id });
    }
    setIsDeleting(false);
    setShowDeleteDialog(false);
  };

  // Render content based on state
  const renderContent = () => {
    if (error) {
      return <ErrorState error={error} />;
    }

    if (widgetState === "empty") {
      return <EmptyState chartType={chart.chart_type} isDropTarget={isOver} />;
    }

    if (widgetState === "pending") {
      return <PendingState gistTitle={gistTitle} />;
    }

    // Configured state - show chart or loading
    if (isExecuting || isRefreshing) {
      return (
        <div className="h-full flex items-center justify-center">
          <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
        </div>
      );
    }

    if (!data) {
      return (
        <div className="h-full flex items-center justify-center">
          <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
        </div>
      );
    }

    if (data.row_count === 0) {
      return (
        <div className="h-full flex items-center justify-center text-muted-foreground text-sm">
          No data
        </div>
      );
    }

    return (
      <ChartRenderer
        type={chart.chart_type}
        data={data.data}
        schema={data.schema}
        config={chart.chart_config}
        drillConfig={chart.drill_down}
        onDrillClick={onDrillClick}
      />
    );
  };

  return (
    <>
      <Card
        ref={setNodeRef}
        onClick={onSelect}
        className={cn(
          "overflow-hidden cursor-pointer transition-all h-full",
          isSelected && "ring-2 ring-primary",
          isOver && "ring-2 ring-primary ring-dashed bg-primary/5"
        )}
      >
        <CardHeader className="p-3 pb-0">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 min-w-0">
              {/* Drag handle for repositioning */}
              <div className="chart-drag-handle cursor-grab active:cursor-grabbing p-0.5 -ml-1 hover:bg-accent rounded">
                <GripVertical className="h-4 w-4 text-muted-foreground" />
              </div>
              <ChartIcon className="h-4 w-4 text-muted-foreground flex-shrink-0" />
              <CardTitle className="text-sm font-medium truncate">{chart.name}</CardTitle>
            </div>
            <div className="flex items-center gap-1">
              {widgetState === "configured" && (
                <Button
                  variant="ghost"
                  size="icon"
                  className="h-6 w-6"
                  onClick={(e) => {
                    e.stopPropagation();
                    handleRefresh();
                  }}
                  disabled={isRefreshing}
                  aria-label="Refresh chart"
                >
                  <RefreshCw className={`h-3 w-3 ${isRefreshing ? "animate-spin" : ""}`} />
                </Button>
              )}
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button
                    variant="ghost"
                    size="icon"
                    className="h-6 w-6"
                    onClick={(e) => e.stopPropagation()}
                    aria-label="Chart actions"
                  >
                    <MoreVertical className="h-3 w-3" />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end">
                  <DropdownMenuItem
                    onClick={(e) => {
                      e.stopPropagation();
                      onSelect();
                    }}
                  >
                    <Edit className="h-4 w-4 mr-2" />
                    Configure
                  </DropdownMenuItem>
                  {data && (
                    <DropdownMenuItem disabled>
                      <Download className="h-4 w-4 mr-2" />
                      Export CSV
                    </DropdownMenuItem>
                  )}
                  <DropdownMenuSeparator />
                  <DropdownMenuItem
                    className="text-destructive"
                    onClick={(e) => {
                      e.stopPropagation();
                      setShowDeleteDialog(true);
                    }}
                  >
                    <Trash2 className="h-4 w-4 mr-2" />
                    Delete
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            </div>
          </div>
        </CardHeader>
        <CardContent className="p-3 pt-2 h-[calc(100%-44px)]">{renderContent()}</CardContent>
      </Card>

      <AlertDialog open={showDeleteDialog} onOpenChange={setShowDeleteDialog}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete Chart</AlertDialogTitle>
            <AlertDialogDescription>
              Are you sure you want to delete &quot;{chart.name}&quot;? This action cannot be undone.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={isDeleting}>Cancel</AlertDialogCancel>
            <AlertDialogAction
              className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
              onClick={handleDelete}
              disabled={isDeleting}
            >
              {isDeleting && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
              Delete
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}
