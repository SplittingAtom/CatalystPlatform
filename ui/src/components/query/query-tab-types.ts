import type { QueryMode, VisualQueryState } from "./types";

function generateId(): string {
  return `tab-${Date.now()}-${Math.random().toString(36).slice(2, 11)}`;
}

export type ResultViewMode = "table" | "chart";
export type InlineChartType = "bar" | "line" | "pie" | "heatmap";

export type XAxisSort = "none" | "asc" | "desc";

export interface InlineChartConfig {
  chartType: InlineChartType;
  xAxis: string | null;
  xAxisSort?: XAxisSort;
  yAxis: string[];
  seriesColors?: Record<string, string>;
  valueField?: string | null;
  showLegend: boolean;
  smooth: boolean;
  stacked: boolean;
}

export interface QueryTabState {
  id: string;
  title: string;
  titleManuallySet: boolean;
  sql: string;
  mode: QueryMode;
  queryBackend: "rest" | "rust";
  visualState?: VisualQueryState;
  cursorPosition?: { head: number; from: number; to: number };
  editorHeight?: number;
  viewMode?: ResultViewMode;
  chartConfig?: InlineChartConfig;
  createdAt: number;
}

export interface QueryTabsState {
  tabs: QueryTabState[];
  activeTabId: string;
}

export const MAX_TABS = 10;

export function createDefaultTab(id?: string): QueryTabState {
  return {
    id: id ?? generateId(),
    title: "New Query",
    titleManuallySet: false,
    sql: "",
    mode: "sql",
    queryBackend: "rest",
    createdAt: Date.now(),
  };
}

/**
 * Derives a tab title from SQL text.
 * Extracts the first table reference from a FROM clause,
 * falling back to the first 30 characters of the SQL.
 */
export function deriveTabTitle(sql: string): string {
  if (!sql.trim()) return "New Query";

  // Try to extract table name from FROM clause
  const fromMatch = sql.match(/\bFROM\s+(\S+)/i);
  if (fromMatch) {
    const tableName = fromMatch[1].replace(/[`"[\]]/g, "");
    // Use the last segment of dotted names (e.g., "baseball.mlb.batting" -> "batting")
    const parts = tableName.split(".");
    const shortName = parts[parts.length - 1];
    if (shortName && shortName.length <= 30) {
      return shortName;
    }
  }

  // Fallback to first 30 chars
  const cleaned = sql.replace(/\s+/g, " ").trim();
  if (cleaned.length <= 30) return cleaned;
  return cleaned.slice(0, 27) + "...";
}
