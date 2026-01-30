/**
 * TypeScript types for BI (Business Intelligence) module
 */

// ============================================================================
// Enums
// ============================================================================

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
  // Advanced Charts (requires bi_advanced_charts flag)
  | "sankey"
  | "sunburst"
  | "candlestick"
  | "parallel"
  | "calendar";

export type DataSourceType = "sql" | "visual" | "gist";

export type ChangeType = "create" | "update" | "restore";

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

export interface DrillHistoryEntry {
  dashboard_id: string;
  dashboard_name: string;
  filter_values: Record<string, unknown>;
  timestamp: number;
}

// ============================================================================
// Layout & Configuration
// ============================================================================

export interface LayoutConfig {
  x: number;
  y: number;
  w: number;
  h: number;
}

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

export interface SqlDataSource {
  type: "sql";
  sql: string;
  parameters?: Record<string, unknown>;
}

export interface VisualDataSource {
  type: "visual";
  table: string;
  columns: string[];
  joins?: Array<Record<string, unknown>>;
  filters?: Array<Record<string, unknown>>;
  group_by?: string[];
  order_by?: Array<{ column: string; direction: "ASC" | "DESC" }>;
  limit?: number;
}

export interface GistDataSource {
  type: "gist";
  gist_id: string;
  gist_version?: number | null;
  resolved_sql?: string | null;
  parameters?: Record<string, unknown>;
}

export type DataSource = SqlDataSource | VisualDataSource | GistDataSource;

export interface FilterConfig {
  id: string;
  field: string;
  label?: string;
  filter_type: "select" | "multi-select" | "range" | "date";
  default_value?: unknown;
  options?: unknown[];
}

export interface DashboardSettings {
  refresh_interval: number;
  theme: "system" | "light" | "dark" | "tokyo-night";
  columns: number;
  row_height: number;
  compact_type: "vertical" | "horizontal" | null;
}

// ============================================================================
// Dashboard Types
// ============================================================================

export interface Dashboard {
  id: string;
  name: string;
  description: string | null;
  owner_id: string;
  layout: Array<Record<string, unknown>>;
  settings: DashboardSettings;
  global_filters: FilterConfig[];
  is_template: boolean;
  is_public: boolean;
  template_id: string | null;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface DashboardSummary {
  id: string;
  name: string;
  description: string | null;
  owner_id: string;
  chart_count: number;
  is_template: boolean;
  is_public: boolean;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface DashboardCreate {
  name: string;
  description?: string;
  settings?: Partial<DashboardSettings>;
  template_id?: string;
  is_public?: boolean;
}

export interface DashboardUpdate {
  name?: string;
  description?: string;
  layout?: Array<Record<string, unknown>>;
  settings?: Partial<DashboardSettings>;
  global_filters?: FilterConfig[];
  is_public?: boolean;
}

export interface DashboardListResponse {
  dashboards: DashboardSummary[];
  total: number;
}

// ============================================================================
// Dashboard Version Types
// ============================================================================

export interface DashboardVersion {
  id: number;
  dashboard_id: string;
  version: number;
  name: string;
  description: string | null;
  layout: Array<Record<string, unknown>>;
  settings: Record<string, unknown>;
  global_filters: Array<Record<string, unknown>>;
  change_type: ChangeType;
  changed_by: string;
  changed_at: string;
  change_reason: string | null;
  previous_layout: Array<Record<string, unknown>> | null;
  previous_settings: Record<string, unknown> | null;
}

export interface RestoreVersionRequest {
  version: number;
  reason?: string;
}

// ============================================================================
// Chart Types
// ============================================================================

export interface Chart {
  id: string;
  dashboard_id: string;
  name: string;
  description: string | null;
  chart_type: ChartType;
  data_source: DataSource;
  chart_config: ChartConfig;
  layout_config: LayoutConfig;
  filters: FilterConfig[];
  drill_down: DrillThroughConfig | null;
  cache_ttl: number;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface ChartCreate {
  name: string;
  description?: string;
  chart_type: ChartType;
  data_source: DataSource;
  chart_config?: ChartConfig;
  layout_config?: LayoutConfig;
  filters?: FilterConfig[];
  cache_ttl?: number;
}

export interface ChartUpdate {
  name?: string;
  description?: string;
  chart_type?: ChartType;
  data_source?: DataSource;
  chart_config?: ChartConfig;
  layout_config?: LayoutConfig;
  filters?: FilterConfig[];
  drill_down?: DrillThroughConfig | null;
  cache_ttl?: number;
}

// ============================================================================
// Chart Execution Types
// ============================================================================

export interface ChartExecuteRequest {
  filter_values?: Record<string, unknown>;
  limit?: number;
}

export interface ChartExecuteResponse {
  chart_id: string;
  schema: Array<{ name: string; type: string }>;
  data: Record<string, unknown[]>;
  row_count: number;
  cached: boolean;
  executed_at: string;
}

export interface ChartPreviewRequest {
  data_source: DataSource;
  filter_values?: Record<string, unknown>;
  limit?: number;
}

export interface ChartPreviewResponse {
  schema: Array<{ name: string; type: string }>;
  data: Record<string, unknown[]>;
  row_count: number;
  sql: string;
}

export interface ExecuteAllResponse {
  dashboard_id: string;
  results: Record<string, ChartExecuteResponse>;
  executed_at: string;
}

// ============================================================================
// Template Types
// ============================================================================

export interface Template {
  id: string;
  name: string;
  description: string | null;
  category: string;
  thumbnail_url: string | null;
  dashboard_config: Record<string, unknown>;
  tags: string[];
  is_active: boolean;
  usage_count: number;
  created_at: string;
  updated_at: string;
}

export interface TemplateListResponse {
  templates: Template[];
  total: number;
}

// ============================================================================
// Duplicate Request
// ============================================================================

export interface DuplicateDashboardRequest {
  name?: string;
}

// ============================================================================
// Gist Integration Types
// ============================================================================

export interface AttachGistRequest {
  gist_id: string;
  version?: number | null;
}

export interface AttachGistResponse {
  chart_id: string;
  gist_id: string;
  gist_title: string;
  gist_version: number;
  schema: Array<{ name: string; type: string }>;
  sample_data: Record<string, unknown[]>;
  row_count: number;
}

export interface ChartSchemaResponse {
  chart_id: string;
  schema: Array<{ name: string; type: string }>;
  numeric_columns: string[];
  category_columns: string[];
  date_columns: string[];
}

export interface QuickChartCreate {
  chart_type: ChartType;
  position?: LayoutConfig;
}

// ============================================================================
// Drag & Drop Types
// ============================================================================

export type DragItemType = "visualization" | "gist";

export interface DraggedVisualization {
  type: "visualization";
  chartType: ChartType;
}

export interface DraggedGist {
  type: "gist";
  gistId: string;
  gistTitle: string;
}

export type DraggedItem = DraggedVisualization | DraggedGist;

export type DropTargetType = "canvas" | "chart";

export interface CanvasDropTarget {
  type: "canvas";
  position: { x: number; y: number };
}

export interface ChartDropTarget {
  type: "chart";
  chartId: string;
}

export type DropTarget = CanvasDropTarget | ChartDropTarget;

// ============================================================================
// Chart Widget States
// ============================================================================

export type ChartWidgetState = "empty" | "pending" | "configured" | "error";

export interface ChartWidgetStatus {
  state: ChartWidgetState;
  message?: string;
  gistTitle?: string;
}
