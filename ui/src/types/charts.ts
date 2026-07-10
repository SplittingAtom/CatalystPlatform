/**
 * TypeScript types for chart rendering (ECharts)
 */

export type ChartType =
  // Basic Charts
  | "bar"
  | "line"
  | "area"
  | "pie"
  | "donut"
  | "scatter"
  | "gauge"
  | "kpi"
  | "treemap"
  | "table"
  // Statistical Charts
  | "heatmap"
  | "funnel"
  | "radar"
  | "waterfall"
  | "boxplot"
  // Advanced Charts
  | "sankey"
  | "sunburst"
  | "candlestick"
  | "parallel"
  | "calendar";

// ============================================================================
// Drill-Through Types
// ============================================================================

export type DrillTargetType = "filter" | "dashboard" | "url";

export interface DrillThroughConfig {
  enabled: boolean;
  target_type: DrillTargetType;
  filter_field?: string;
  target_dashboard_id?: string;
  parameter_mapping?: Record<string, string>;
  url_template?: string;
  open_in_new_tab?: boolean;
}

export interface DrillClickEvent {
  dimension: string;
  value: string | number;
  dataIndex: number;
  seriesName?: string;
}

// ============================================================================
// Configuration
// ============================================================================

export interface AxisConfig {
  field: string;
  label?: string;
  format?: string;
  aggregate?: string;
}

export interface ChartConfig {
  title?: string;
  subtitle?: string;
  x_axis?: AxisConfig;
  y_axis?: AxisConfig;
  series?: AxisConfig[];
  colors?: string[];
  show_legend?: boolean;
  legend_position?: string;
  show_labels?: boolean;
  stacked?: boolean;
  smooth?: boolean;
  // KPI-specific
  value_field?: string;
  comparison_field?: string;
  trend_direction?: "up" | "down" | "neutral";
  // Gauge-specific
  min_value?: number;
  max_value?: number;
  thresholds?: Array<{ value: number; color: string }>;
  // Heatmap-specific
  x_category_field?: string;
  y_category_field?: string;
  heat_value_field?: string;
  // Funnel-specific
  name_field?: string;
  // Radar-specific
  indicators?: Array<{ name: string; max?: number }>;
  radar_shape?: "polygon" | "circle";
  // Waterfall-specific
  positive_color?: string;
  negative_color?: string;
  total_color?: string;
  // Boxplot-specific
  category_field?: string;
  values_field?: string;
  // Sankey-specific
  source_field?: string;
  target_field?: string;
  link_value_field?: string;
  // Sunburst-specific
  hierarchy_fields?: string[];
  // Candlestick-specific (OHLC)
  date_field?: string;
  open_field?: string;
  high_field?: string;
  low_field?: string;
  close_field?: string;
  // Parallel-specific
  dimension_fields?: string[];
  // Calendar-specific
  calendar_date_field?: string;
  calendar_value_field?: string;
  calendar_year?: number;
}
