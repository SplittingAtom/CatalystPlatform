"use client";

import { useEffect, useCallback, useRef } from "react";
import {
  DndContext,
  DragOverlay,
  PointerSensor,
  useSensor,
  useSensors,
  type DragEndEvent,
  type DragStartEvent,
} from "@dnd-kit/core";
import { ArrowLeft, BarChart3, Database, Filter, Loader2, MoreVertical, RefreshCw, History, Settings, Share2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  getDashboard,
  listCharts,
  executeAllCharts,
  executeChart,
  createQuickChart,
  attachGistToChart,
  getChartSchema,
} from "@/lib/bi-api";
import { cn } from "@/lib/utils";
import {
  DashboardEditorProvider,
  useDashboardEditor,
} from "./dashboard-editor-context";
import { BiSidebar } from "./sidebar/bi-sidebar";
import { BiCanvas } from "./canvas/bi-canvas";
import { ChartPropertiesPanel } from "./properties/chart-properties";
import { DashboardSettingsDialog } from "../dashboard-settings-dialog";
import { VersionHistoryDialog } from "../version-history-dialog";
import { FilterPanel, FilterConfigDialog } from "../filters";
import { ShareDashboardDialog } from "../share-dashboard-dialog";
import { DrillBreadcrumb } from "../drill";
import type { ChartType, DraggedVisualization, DraggedGist, LayoutConfig } from "@/types/bi";
import { useState } from "react";

// ============================================================================
// Drag Overlay Content
// ============================================================================

interface DragOverlayContentProps {
  item: DraggedVisualization | DraggedGist;
}

function DragOverlayContent({ item }: DragOverlayContentProps) {
  if (item.type === "visualization") {
    return (
      <div className="flex items-center gap-2 px-3 py-2 rounded-lg bg-primary text-primary-foreground shadow-lg">
        <BarChart3 className="h-4 w-4" />
        <span className="text-sm font-medium capitalize">{item.chartType} Chart</span>
      </div>
    );
  }

  return (
    <div className="flex items-center gap-2 px-3 py-2 rounded-lg bg-primary text-primary-foreground shadow-lg max-w-xs">
      <Database className="h-4 w-4 flex-shrink-0" />
      <span className="text-sm font-medium truncate">{item.gistTitle}</span>
    </div>
  );
}

// ============================================================================
// Editor Content (inside provider)
// ============================================================================

interface EditorContentProps {
  dashboardId: string;
  onBack: () => void;
}

function EditorContent({ dashboardId, onBack }: EditorContentProps) {
  const { state, dispatch, setDraggedItem, setFilterValue, clearFilterValues, toggleFiltersExpanded, navigateDrillHistory, clearDrillHistory } = useDashboardEditor();
  const [isSettingsOpen, setIsSettingsOpen] = useState(false);
  const [isHistoryOpen, setIsHistoryOpen] = useState(false);
  const [isFiltersConfigOpen, setIsFiltersConfigOpen] = useState(false);
  const [isShareOpen, setIsShareOpen] = useState(false);
  const [isSidebarCollapsed, setIsSidebarCollapsed] = useState(() => {
    if (typeof window !== "undefined") {
      return localStorage.getItem("bi-sidebar-collapsed") === "true";
    }
    return false;
  });

  // Debounce timer for filter changes
  const filterDebounceRef = useRef<NodeJS.Timeout | null>(null);

  const toggleSidebar = () => {
    const newValue = !isSidebarCollapsed;
    setIsSidebarCollapsed(newValue);
    localStorage.setItem("bi-sidebar-collapsed", String(newValue));
  };

  // Configure sensors with 8px activation distance
  const sensors = useSensors(
    useSensor(PointerSensor, {
      activationConstraint: { distance: 8 },
    })
  );

  // Load dashboard and charts
  const loadDashboard = useCallback(async () => {
    dispatch({ type: "SET_LOADING", payload: true });

    const [dashboardResult, chartsResult] = await Promise.all([
      getDashboard(dashboardId),
      listCharts(dashboardId),
    ]);

    if (dashboardResult.error) {
      dispatch({ type: "SET_ERROR", payload: dashboardResult.error });
      return;
    }

    if (dashboardResult.data && chartsResult.data) {
      dispatch({
        type: "LOAD_DASHBOARD",
        payload: {
          dashboard: dashboardResult.data,
          charts: chartsResult.data,
        },
      });
    }
  }, [dashboardId, dispatch]);

  // Execute all charts with current filter values
  const executeCharts = useCallback(async () => {
    if (state.charts.length === 0) return;

    dispatch({ type: "SET_REFRESHING", payload: true });

    // Only pass filter values that have actual values
    const activeFilters: Record<string, unknown> = {};
    for (const [key, value] of Object.entries(state.filterValues)) {
      if (value !== null && value !== undefined) {
        activeFilters[key] = value;
      }
    }

    const result = await executeAllCharts(
      dashboardId,
      Object.keys(activeFilters).length > 0 ? activeFilters : undefined
    );
    if (result.data) {
      dispatch({ type: "SET_ALL_CHART_DATA", payload: result.data.results });
    }

    dispatch({ type: "SET_REFRESHING", payload: false });
  }, [dashboardId, state.charts.length, state.filterValues, dispatch]);

  // Load on mount
  useEffect(() => {
    loadDashboard();
  }, [loadDashboard]);

  // Execute charts when they load
  useEffect(() => {
    if (state.charts.length > 0 && !state.isLoading) {
      executeCharts();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state.charts.length, state.isLoading]);

  // Re-execute charts when filter values change (debounced)
  useEffect(() => {
    if (state.charts.length === 0 || state.isLoading) return;

    // Clear any pending debounce
    if (filterDebounceRef.current) {
      clearTimeout(filterDebounceRef.current);
    }

    // Debounce the execution by 300ms
    filterDebounceRef.current = setTimeout(() => {
      executeCharts();
    }, 300);

    return () => {
      if (filterDebounceRef.current) {
        clearTimeout(filterDebounceRef.current);
      }
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state.filterValues]);

  // Handle drag start
  const handleDragStart = (event: DragStartEvent) => {
    const data = event.active.data.current as DraggedVisualization | DraggedGist;
    setDraggedItem(data);
  };

  // Handle drag end
  const handleDragEnd = async (event: DragEndEvent) => {
    const { active, over } = event;
    setDraggedItem(null);

    if (!over) return;

    const dragData = active.data.current as DraggedVisualization | DraggedGist;
    const dropData = over.data.current as { type: string; chartId?: string };

    // Case 1: Visualization dropped on canvas → Create new chart
    if (dragData.type === "visualization" && dropData.type === "canvas") {
      const chartType = (dragData as DraggedVisualization).chartType;

      // Calculate position (simple grid placement)
      const existingCharts = state.charts.length;
      const position: LayoutConfig = {
        x: (existingCharts * 6) % 12,
        y: Math.floor((existingCharts * 6) / 12) * 4,
        w: 6,
        h: 4,
      };

      const result = await createQuickChart(dashboardId, {
        chart_type: chartType,
        position,
      });

      if (result.data) {
        dispatch({ type: "ADD_CHART", payload: result.data });
      }
    }

    // Case 2: Gist dropped on chart → Attach gist to chart
    if (dragData.type === "gist" && dropData.type === "chart" && dropData.chartId) {
      const gistData = dragData as DraggedGist;

      dispatch({
        type: "SET_EXECUTING",
        payload: { chartId: dropData.chartId, executing: true },
      });

      const result = await attachGistToChart(dropData.chartId, {
        gist_id: gistData.gistId,
      });

      if (result.data) {
        // Reload chart to get updated data source
        const chartsResult = await listCharts(dashboardId);
        if (chartsResult.data) {
          const updatedChart = chartsResult.data.find((c) => c.id === dropData.chartId);
          if (updatedChart) {
            dispatch({
              type: "UPDATE_CHART",
              payload: { chartId: dropData.chartId, chart: updatedChart },
            });
          }
        }

        // Load schema for the chart
        const schemaResult = await getChartSchema(dropData.chartId);
        if (schemaResult.data) {
          dispatch({
            type: "SET_CHART_SCHEMA",
            payload: { chartId: dropData.chartId, schema: schemaResult.data },
          });
        }

        // Auto-execute the chart since backend pre-configured the axes
        const execResult = await executeChart(dropData.chartId);
        if (execResult.data) {
          dispatch({
            type: "SET_CHART_DATA",
            payload: { chartId: dropData.chartId, data: execResult.data },
          });
        }

        // Select the chart to show properties panel
        dispatch({ type: "SELECT_CHART", payload: dropData.chartId });
      } else if (result.error) {
        dispatch({
          type: "SET_CHART_ERROR",
          payload: { chartId: dropData.chartId, error: result.error },
        });
      }

      dispatch({
        type: "SET_EXECUTING",
        payload: { chartId: dropData.chartId, executing: false },
      });
    }
  };

  // Handle settings save
  const handleSettingsSaved = () => {
    setIsSettingsOpen(false);
    loadDashboard();
  };

  // Handle version restore
  const handleVersionRestored = () => {
    setIsHistoryOpen(false);
    loadDashboard();
  };

  // Handle filter config saved
  const handleFiltersConfigSaved = () => {
    setIsFiltersConfigOpen(false);
    loadDashboard();
  };

  // Loading state
  if (state.isLoading) {
    return (
      <div className="h-full flex items-center justify-center">
        <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
      </div>
    );
  }

  // Error state
  if (state.error || !state.dashboard) {
    return (
      <div className="h-full flex flex-col items-center justify-center gap-4">
        <p className="text-destructive">{state.error || "Dashboard not found"}</p>
        <Button variant="outline" onClick={onBack}>
          <ArrowLeft className="h-4 w-4 mr-2" />
          Back to Dashboards
        </Button>
      </div>
    );
  }

  return (
    <DndContext
      sensors={sensors}
      onDragStart={handleDragStart}
      onDragEnd={handleDragEnd}
    >
      <div className="h-full flex flex-col">
        {/* Header */}
        <div className="flex items-center justify-between px-4 py-3 border-b border-border bg-background">
          <div className="flex items-center gap-3">
            <Button variant="ghost" size="icon" onClick={onBack} aria-label="Back to dashboards">
              <ArrowLeft className="h-4 w-4" />
            </Button>
            <div>
              <h2 className="font-semibold">{state.dashboard.name}</h2>
              {state.dashboard.description && (
                <p className="text-sm text-muted-foreground">{state.dashboard.description}</p>
              )}
            </div>
          </div>

          <div className="flex items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              onClick={executeCharts}
              disabled={state.isRefreshing || state.charts.length === 0}
            >
              <RefreshCw
                className={cn("h-4 w-4 mr-2", state.isRefreshing && "animate-spin")}
              />
              Refresh
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => setIsShareOpen(true)}
            >
              <Share2 className="h-4 w-4 mr-2" />
              Share
            </Button>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="ghost" size="icon" aria-label="Dashboard options">
                  <MoreVertical className="h-4 w-4" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem onClick={() => setIsSettingsOpen(true)}>
                  <Settings className="h-4 w-4 mr-2" />
                  Settings
                </DropdownMenuItem>
                <DropdownMenuItem onClick={() => setIsFiltersConfigOpen(true)}>
                  <Filter className="h-4 w-4 mr-2" />
                  Configure Filters
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                <DropdownMenuItem onClick={() => setIsHistoryOpen(true)}>
                  <History className="h-4 w-4 mr-2" />
                  Version History
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        </div>

        {/* Drill Breadcrumb */}
        {state.drillHistory.length > 0 && state.dashboard && (
          <DrillBreadcrumb
            history={state.drillHistory}
            currentDashboardName={state.dashboard.name}
            onNavigate={navigateDrillHistory}
            onClear={clearDrillHistory}
          />
        )}

        {/* Global Filters Panel */}
        {state.dashboard.global_filters.length > 0 && (
          <FilterPanel
            filters={state.dashboard.global_filters}
            filterValues={state.filterValues}
            onFilterChange={setFilterValue}
            onClearAll={clearFilterValues}
            isExpanded={state.isFiltersExpanded}
            onToggleExpanded={toggleFiltersExpanded}
            dashboardId={dashboardId}
          />
        )}

        {/* Main Content */}
        <div className="flex-1 flex overflow-hidden">
          {/* Left Sidebar - full height with scroll for SQL queries */}
          <div
            className={cn(
              "flex-shrink-0 h-full transition-all duration-200",
              isSidebarCollapsed ? "w-12" : "w-80"
            )}
          >
            <BiSidebar
              collapsed={isSidebarCollapsed}
              onToggleCollapse={toggleSidebar}
            />
          </div>

          {/* Canvas */}
          <div className="flex-1 overflow-hidden">
            <BiCanvas />
          </div>

          {/* Right Properties Panel */}
          <div className="w-72 flex-shrink-0">
            <ChartPropertiesPanel />
          </div>
        </div>
      </div>

      {/* Drag Overlay */}
      <DragOverlay>
        {state.draggedItem && <DragOverlayContent item={state.draggedItem} />}
      </DragOverlay>

      {/* Settings Dialog */}
      {state.dashboard && (
        <DashboardSettingsDialog
          open={isSettingsOpen}
          onOpenChange={setIsSettingsOpen}
          dashboard={state.dashboard}
          onSaved={handleSettingsSaved}
        />
      )}

      {/* Version History Dialog */}
      <VersionHistoryDialog
        open={isHistoryOpen}
        onOpenChange={setIsHistoryOpen}
        dashboardId={dashboardId}
        onRestored={handleVersionRestored}
      />

      {/* Filter Config Dialog */}
      {state.dashboard && (
        <FilterConfigDialog
          open={isFiltersConfigOpen}
          onOpenChange={setIsFiltersConfigOpen}
          dashboard={state.dashboard}
          chartSchemas={state.chartSchemas}
          onSaved={handleFiltersConfigSaved}
        />
      )}

      {/* Share Dialog */}
      <ShareDashboardDialog
        dashboardId={dashboardId}
        open={isShareOpen}
        onOpenChange={setIsShareOpen}
      />
    </DndContext>
  );
}

// ============================================================================
// Dashboard Editor View (with provider)
// ============================================================================

interface DashboardEditorViewProps {
  dashboardId: string;
  onBack: () => void;
}

export function DashboardEditorView({ dashboardId, onBack }: DashboardEditorViewProps) {
  return (
    <DashboardEditorProvider>
      <EditorContent dashboardId={dashboardId} onBack={onBack} />
    </DashboardEditorProvider>
  );
}
