"use client";

import { createContext, useContext, useReducer, useCallback, type ReactNode } from "react";
import type {
  Chart,
  Dashboard,
  DraggedItem,
  DropTarget,
  ChartExecuteResponse,
  ChartSchemaResponse,
  DrillClickEvent,
  DrillHistoryEntry,
} from "@/types/bi";

// ============================================================================
// State
// ============================================================================

interface DashboardEditorState {
  // Dashboard data
  dashboard: Dashboard | null;
  charts: Chart[];

  // Selection
  selectedChartId: string | null;

  // Drag state
  draggedItem: DraggedItem | null;
  dropTarget: DropTarget | null;

  // Data
  chartData: Record<string, ChartExecuteResponse>;
  chartSchemas: Record<string, ChartSchemaResponse>;

  // UI state
  isLoading: boolean;
  isRefreshing: boolean;
  error: string | null;

  // Executing charts
  executingCharts: Set<string>;
  chartErrors: Record<string, string>;

  // Global filters
  filterValues: Record<string, unknown>;
  isFiltersExpanded: boolean;

  // Drill-through state
  drillHistory: DrillHistoryEntry[];
}

// Maximum number of drill history entries to prevent unbounded memory growth
const MAX_DRILL_HISTORY = 20;

const initialState: DashboardEditorState = {
  dashboard: null,
  charts: [],
  selectedChartId: null,
  draggedItem: null,
  dropTarget: null,
  chartData: {},
  chartSchemas: {},
  isLoading: true,
  isRefreshing: false,
  error: null,
  executingCharts: new Set(),
  chartErrors: {},
  filterValues: {},
  isFiltersExpanded: true,
  drillHistory: [],
};

// ============================================================================
// Actions
// ============================================================================

type DashboardEditorAction =
  | { type: "SET_LOADING"; payload: boolean }
  | { type: "SET_ERROR"; payload: string | null }
  | { type: "LOAD_DASHBOARD"; payload: { dashboard: Dashboard; charts: Chart[] } }
  | { type: "ADD_CHART"; payload: Chart }
  | { type: "UPDATE_CHART"; payload: { chartId: string; chart: Chart } }
  | { type: "DELETE_CHART"; payload: string }
  | { type: "SELECT_CHART"; payload: string | null }
  | { type: "SET_DRAG_STATE"; payload: DraggedItem | null }
  | { type: "SET_DROP_TARGET"; payload: DropTarget | null }
  | { type: "SET_CHART_DATA"; payload: { chartId: string; data: ChartExecuteResponse } }
  | { type: "SET_ALL_CHART_DATA"; payload: Record<string, ChartExecuteResponse> }
  | { type: "SET_CHART_SCHEMA"; payload: { chartId: string; schema: ChartSchemaResponse } }
  | { type: "SET_CHART_ERROR"; payload: { chartId: string; error: string } }
  | { type: "CLEAR_CHART_ERROR"; payload: string }
  | { type: "SET_EXECUTING"; payload: { chartId: string; executing: boolean } }
  | { type: "SET_REFRESHING"; payload: boolean }
  | { type: "SET_FILTER_VALUE"; payload: { filterId: string; value: unknown } }
  | { type: "CLEAR_FILTER_VALUES" }
  | { type: "TOGGLE_FILTERS_EXPANDED" }
  | { type: "PUSH_DRILL_HISTORY"; payload: DrillHistoryEntry }
  | { type: "POP_DRILL_HISTORY" }
  | { type: "NAVIGATE_DRILL_HISTORY"; payload: number }
  | { type: "CLEAR_DRILL_HISTORY" };

function dashboardEditorReducer(
  state: DashboardEditorState,
  action: DashboardEditorAction
): DashboardEditorState {
  switch (action.type) {
    case "SET_LOADING":
      return { ...state, isLoading: action.payload };

    case "SET_ERROR":
      return { ...state, error: action.payload, isLoading: false };

    case "LOAD_DASHBOARD":
      return {
        ...state,
        dashboard: action.payload.dashboard,
        charts: action.payload.charts,
        isLoading: false,
        error: null,
      };

    case "ADD_CHART":
      return {
        ...state,
        charts: [...state.charts, action.payload],
        selectedChartId: action.payload.id,
      };

    case "UPDATE_CHART":
      return {
        ...state,
        charts: state.charts.map((c) =>
          c.id === action.payload.chartId ? action.payload.chart : c
        ),
      };

    case "DELETE_CHART": {
      const newChartData = { ...state.chartData };
      delete newChartData[action.payload];
      const newChartSchemas = { ...state.chartSchemas };
      delete newChartSchemas[action.payload];
      return {
        ...state,
        charts: state.charts.filter((c) => c.id !== action.payload),
        chartData: newChartData,
        chartSchemas: newChartSchemas,
        selectedChartId:
          state.selectedChartId === action.payload ? null : state.selectedChartId,
      };
    }

    case "SELECT_CHART":
      return { ...state, selectedChartId: action.payload };

    case "SET_DRAG_STATE":
      return { ...state, draggedItem: action.payload };

    case "SET_DROP_TARGET":
      return { ...state, dropTarget: action.payload };

    case "SET_CHART_DATA":
      return {
        ...state,
        chartData: {
          ...state.chartData,
          [action.payload.chartId]: action.payload.data,
        },
      };

    case "SET_ALL_CHART_DATA":
      return { ...state, chartData: action.payload };

    case "SET_CHART_SCHEMA":
      return {
        ...state,
        chartSchemas: {
          ...state.chartSchemas,
          [action.payload.chartId]: action.payload.schema,
        },
      };

    case "SET_CHART_ERROR":
      return {
        ...state,
        chartErrors: {
          ...state.chartErrors,
          [action.payload.chartId]: action.payload.error,
        },
      };

    case "CLEAR_CHART_ERROR": {
      const newErrors = { ...state.chartErrors };
      delete newErrors[action.payload];
      return { ...state, chartErrors: newErrors };
    }

    case "SET_EXECUTING": {
      const newSet = new Set(state.executingCharts);
      if (action.payload.executing) {
        newSet.add(action.payload.chartId);
      } else {
        newSet.delete(action.payload.chartId);
      }
      return { ...state, executingCharts: newSet };
    }

    case "SET_REFRESHING":
      return { ...state, isRefreshing: action.payload };

    case "SET_FILTER_VALUE":
      return {
        ...state,
        filterValues: {
          ...state.filterValues,
          [action.payload.filterId]: action.payload.value,
        },
      };

    case "CLEAR_FILTER_VALUES":
      return { ...state, filterValues: {} };

    case "TOGGLE_FILTERS_EXPANDED":
      return { ...state, isFiltersExpanded: !state.isFiltersExpanded };

    case "PUSH_DRILL_HISTORY":
      return {
        ...state,
        // Limit history to prevent unbounded memory growth
        drillHistory: [
          ...state.drillHistory.slice(-(MAX_DRILL_HISTORY - 1)),
          action.payload,
        ],
      };

    case "POP_DRILL_HISTORY": {
      if (state.drillHistory.length === 0) return state;
      const newHistory = state.drillHistory.slice(0, -1);
      const previousEntry = state.drillHistory[state.drillHistory.length - 1];
      return {
        ...state,
        drillHistory: newHistory,
        // Restore filter values from previous entry
        filterValues: previousEntry?.filter_values || {},
      };
    }

    case "NAVIGATE_DRILL_HISTORY": {
      const index = action.payload;
      // Navigate to root (index -1) clears history and filters
      if (index < 0) {
        return { ...state, drillHistory: [], filterValues: {} };
      }
      if (index >= state.drillHistory.length) return state;
      const targetEntry = state.drillHistory[index];
      return {
        ...state,
        drillHistory: state.drillHistory.slice(0, index),
        filterValues: targetEntry?.filter_values || {},
      };
    }

    case "CLEAR_DRILL_HISTORY":
      return { ...state, drillHistory: [], filterValues: {} };

    default:
      return state;
  }
}

// ============================================================================
// Context
// ============================================================================

interface DashboardEditorContextValue {
  state: DashboardEditorState;
  dispatch: React.Dispatch<DashboardEditorAction>;

  // Derived state
  selectedChart: Chart | null;

  // Actions
  selectChart: (chartId: string | null) => void;
  setDraggedItem: (item: DraggedItem | null) => void;
  setDropTarget: (target: DropTarget | null) => void;
  setFilterValue: (filterId: string, value: unknown) => void;
  clearFilterValues: () => void;
  toggleFiltersExpanded: () => void;

  // Drill-through actions
  handleDrillClick: (chartId: string, event: DrillClickEvent) => void;
  navigateDrillHistory: (index: number) => void;
  clearDrillHistory: () => void;
}

const DashboardEditorContext = createContext<DashboardEditorContextValue | null>(null);

export function DashboardEditorProvider({ children }: { children: ReactNode }) {
  const [state, dispatch] = useReducer(dashboardEditorReducer, initialState);

  const selectedChart = state.charts.find((c) => c.id === state.selectedChartId) || null;

  const selectChart = useCallback((chartId: string | null) => {
    dispatch({ type: "SELECT_CHART", payload: chartId });
  }, []);

  const setDraggedItem = useCallback((item: DraggedItem | null) => {
    dispatch({ type: "SET_DRAG_STATE", payload: item });
  }, []);

  const setDropTarget = useCallback((target: DropTarget | null) => {
    dispatch({ type: "SET_DROP_TARGET", payload: target });
  }, []);

  const setFilterValue = useCallback((filterId: string, value: unknown) => {
    dispatch({ type: "SET_FILTER_VALUE", payload: { filterId, value } });
  }, []);

  const clearFilterValues = useCallback(() => {
    dispatch({ type: "CLEAR_FILTER_VALUES" });
  }, []);

  const toggleFiltersExpanded = useCallback(() => {
    dispatch({ type: "TOGGLE_FILTERS_EXPANDED" });
  }, []);

  // Drill-through: Handle click on chart element
  const handleDrillClick = useCallback(
    (chartId: string, event: DrillClickEvent) => {
      const chart = state.charts.find((c) => c.id === chartId);
      if (!chart?.drill_down?.enabled) return;

      const drillConfig = chart.drill_down;

      // Save current state to history before drilling
      if (state.dashboard) {
        dispatch({
          type: "PUSH_DRILL_HISTORY",
          payload: {
            dashboard_id: state.dashboard.id,
            dashboard_name: state.dashboard.name,
            filter_values: { ...state.filterValues },
            timestamp: Date.now(),
          },
        });
      }

      switch (drillConfig.target_type) {
        case "filter": {
          // Apply filter to current dashboard
          const filterField = drillConfig.filter_field || event.dimension;
          dispatch({
            type: "SET_FILTER_VALUE",
            payload: { filterId: filterField, value: event.value },
          });
          break;
        }

        case "dashboard": {
          // Navigate to another dashboard (URL-based navigation)
          if (drillConfig.target_dashboard_id) {
            const params = new URLSearchParams();
            params.set("drill_from", state.dashboard?.id || "");

            // Apply parameter mapping
            if (drillConfig.parameter_mapping) {
              for (const [sourceField, targetFilter] of Object.entries(
                drillConfig.parameter_mapping
              )) {
                if (sourceField === event.dimension) {
                  params.set(`filter_${targetFilter}`, String(event.value));
                }
              }
            } else {
              // Default: pass the clicked value as a filter
              params.set(`filter_${event.dimension}`, String(event.value));
            }

            // Navigate using window.location for cross-dashboard drill
            const url = `/insights/${drillConfig.target_dashboard_id}?${params.toString()}`;
            window.location.href = url;
          }
          break;
        }

        case "url": {
          // Open external URL
          if (drillConfig.url_template) {
            const url = drillConfig.url_template
              .replace("{value}", encodeURIComponent(String(event.value)))
              .replace("{dimension}", encodeURIComponent(event.dimension))
              .replace("{seriesName}", encodeURIComponent(event.seriesName || ""));

            // Validate URL scheme to prevent javascript: injection
            const allowedSchemes = ["http:", "https:"];
            try {
              const parsedUrl = new URL(url);
              if (!allowedSchemes.includes(parsedUrl.protocol)) {
                return; // Block unsafe URL schemes
              }
            } catch {
              // If URL parsing fails, check for dangerous schemes in the raw string
              const lowerUrl = url.toLowerCase().trim();
              if (
                lowerUrl.startsWith("javascript:") ||
                lowerUrl.startsWith("data:") ||
                lowerUrl.startsWith("vbscript:")
              ) {
                return; // Block unsafe URL schemes
              }
            }

            if (drillConfig.open_in_new_tab) {
              window.open(url, "_blank", "noopener,noreferrer");
            } else {
              window.location.href = url;
            }
          }
          break;
        }
      }
    },
    [state.charts, state.dashboard, state.filterValues]
  );

  const navigateDrillHistory = useCallback((index: number) => {
    dispatch({ type: "NAVIGATE_DRILL_HISTORY", payload: index });
  }, []);

  const clearDrillHistory = useCallback(() => {
    dispatch({ type: "CLEAR_DRILL_HISTORY" });
  }, []);

  const value: DashboardEditorContextValue = {
    state,
    dispatch,
    selectedChart,
    selectChart,
    setDraggedItem,
    setDropTarget,
    setFilterValue,
    clearFilterValues,
    toggleFiltersExpanded,
    handleDrillClick,
    navigateDrillHistory,
    clearDrillHistory,
  };

  return (
    <DashboardEditorContext.Provider value={value}>
      {children}
    </DashboardEditorContext.Provider>
  );
}

export function useDashboardEditor() {
  const context = useContext(DashboardEditorContext);
  if (!context) {
    throw new Error("useDashboardEditor must be used within DashboardEditorProvider");
  }
  return context;
}
