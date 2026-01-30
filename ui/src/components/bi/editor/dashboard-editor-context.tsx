"use client";

import { createContext, useContext, useReducer, useCallback, type ReactNode } from "react";
import type {
  Chart,
  ChartType,
  Dashboard,
  DraggedItem,
  DropTarget,
  LayoutConfig,
  ChartExecuteResponse,
  ChartSchemaResponse,
} from "@/types/bi";
import type { GistSummary } from "@/types/gists";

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
}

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
  | { type: "TOGGLE_FILTERS_EXPANDED" };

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
