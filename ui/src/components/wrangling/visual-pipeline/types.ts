/**
 * Type definitions for Visual Pipeline Builder
 * Mirrors backend models/wrangling.py operation types
 */

// ============================================================================
// Operation Types (aligned with backend OperationType enum)
// ============================================================================

export type OperationType =
  // Selection & Filtering
  | "filter"
  | "select"
  | "head"
  | "tail"
  | "slice"
  | "sample"
  | "unique"
  // Column Operations
  | "rename"
  | "drop"
  | "cast"
  | "with_column"
  | "reorder"
  // Sorting
  | "sort"
  | "top_k"
  // Aggregations
  | "group_by"
  | "pivot"
  | "unpivot"
  // Joins
  | "join"
  | "concat"
  // String Operations
  | "str_lower"
  | "str_upper"
  | "str_strip"
  | "str_replace"
  | "str_extract"
  | "str_split"
  | "str_contains"
  | "str_concat"
  // DateTime Operations
  | "dt_extract"
  | "dt_truncate"
  | "dt_offset"
  // Null Handling
  | "fill_null"
  | "drop_nulls"
  // Expressions
  | "when_then"
  | "window"
  | "rolling"
  | "arithmetic"
  // Nested Data
  | "explode"
  | "flatten"
  // Datalake Operations
  | "save_to_existing"
  | "save_to_new";

// ============================================================================
// Operation Category (for grouping in palette)
// ============================================================================

export type OperationCategory =
  | "selection"    // filter, select, head, tail, slice, sample, unique
  | "column"       // rename, drop, cast, with_column, reorder
  | "sorting"      // sort, top_k
  | "aggregation"  // group_by, pivot, unpivot
  | "joins"        // join, concat
  | "string"       // str_* operations
  | "datetime"     // dt_* operations
  | "null"         // fill_null, drop_nulls
  | "expression"   // when_then, window, rolling, arithmetic
  | "nested"       // explode, flatten
  | "datalake";    // save_to_existing, save_to_new

// ============================================================================
// Enums (aligned with backend)
// ============================================================================

export type FilterOperator =
  | "eq" | "ne" | "gt" | "gte" | "lt" | "lte"
  | "in" | "not_in" | "contains" | "not_contains"
  | "starts_with" | "ends_with" | "regex"
  | "is_null" | "is_not_null" | "between";

export type JoinType = "inner" | "left" | "right" | "outer" | "semi" | "anti";

export type AggFunction =
  | "sum" | "mean" | "min" | "max" | "count"
  | "first" | "last" | "std" | "var"
  | "n_unique" | "list" | "median";

export type FillNullStrategy =
  | "value" | "forward" | "backward"
  | "mean" | "min" | "max" | "zero";

export type DataType =
  | "string" | "int32" | "int64"
  | "float32" | "float64" | "boolean"
  | "date" | "datetime";

export type DateTimeComponent =
  | "year" | "month" | "day" | "hour" | "minute" | "second"
  | "weekday" | "week" | "day_of_year" | "quarter";

export type WindowFunction =
  | "sum" | "mean" | "min" | "max" | "count"
  | "rank" | "dense_rank" | "row_number";

export type RollingFunction = "sum" | "mean" | "min" | "max" | "std" | "var";

export type UniqueKeep = "first" | "last" | "any" | "none";

export type ConcatHow = "vertical" | "horizontal" | "diagonal";

// ============================================================================
// Operation Config Types
// ============================================================================

export interface FilterConfig {
  column: string;
  operator: FilterOperator;
  value?: unknown;
  value2?: unknown; // For "between" operator
}

export interface SelectConfig {
  columns: string[];
}

export interface HeadConfig {
  n: number;
}

export interface TailConfig {
  n: number;
}

export interface SliceConfig {
  offset: number;
  length: number;
}

export interface SampleConfig {
  n?: number;
  fraction?: number;
  seed?: number;
}

export interface UniqueConfig {
  columns?: string[];
  keep: UniqueKeep;
}

export interface RenameConfig {
  mapping: Record<string, string>;
}

export interface DropConfig {
  columns: string[];
}

export interface CastConfig {
  column: string;
  dtype: DataType;
}

export interface WithColumnConfig {
  name: string;
  expression: string;
}

export interface ReorderConfig {
  columns: string[];
}

export interface SortConfig {
  columns: string[];
  descending: boolean | boolean[];
  nulls_last: boolean;
}

export interface TopKConfig {
  k: number;
  column: string;
  descending: boolean;
}

export interface AggregationSpec {
  column: string;
  function: AggFunction;
  alias?: string;
}

export interface GroupByConfig {
  group_columns: string[];
  aggregations: AggregationSpec[];
}

export interface PivotConfig {
  on: string;
  index: string[];
  values: string;
  aggregate: AggFunction;
}

export interface UnpivotConfig {
  on: string[];
  index?: string[];
  variable_name: string;
  value_name: string;
}

export interface JoinConfigType {
  right_table: string;
  left_on: string[];
  right_on: string[];
  how: JoinType;
  suffix: string;
}

export interface ConcatConfig {
  tables: string[];
  how: ConcatHow;
}

export interface StrLowerConfig {
  column: string;
  output_column?: string;
}

export interface StrUpperConfig {
  column: string;
  output_column?: string;
}

export interface StrStripConfig {
  column: string;
  output_column?: string;
  characters?: string;
}

export interface StrReplaceConfig {
  column: string;
  pattern: string;
  replacement: string;
  literal: boolean;
  output_column?: string;
}

export interface StrExtractConfig {
  column: string;
  pattern: string;
  group_index: number;
  output_column?: string;
}

export interface StrSplitConfig {
  column: string;
  separator: string;
  output_column?: string;
}

export interface StrContainsConfig {
  column: string;
  pattern: string;
  literal: boolean;
  output_column?: string;
}

export interface StrConcatConfig {
  columns: string[];
  separator: string;
  output_column: string;
}

export interface DtExtractConfig {
  column: string;
  component: DateTimeComponent;
  output_column?: string;
}

export interface DtTruncateConfig {
  column: string;
  every: string;
  output_column?: string;
}

export interface DtOffsetConfig {
  column: string;
  offset: string;
  output_column?: string;
}

export interface FillNullConfig {
  column: string;
  strategy: FillNullStrategy;
  value?: unknown;
  output_column?: string;
}

export interface DropNullsConfig {
  columns?: string[];
}

export interface WhenThenCase {
  when: string;
  then: unknown;
}

export interface WhenThenConfig {
  cases: WhenThenCase[];
  otherwise?: unknown;
  output_column: string;
}

export interface WindowConfig {
  column: string;
  function: WindowFunction;
  partition_by?: string[];
  order_by?: string[];
  descending: boolean;
  output_column: string;
}

export interface RollingConfig {
  column: string;
  function: RollingFunction;
  window_size: number;
  min_periods?: number;
  center: boolean;
  output_column: string;
}

export interface ArithmeticConfig {
  expression: string;
  output_column: string;
}

export interface ExplodeConfig {
  column: string;
}

export interface FlattenConfig {
  column: string;
}

export interface SaveToExistingConfig {
  target_table: string;
  mode: "append" | "overwrite";
}

export interface SaveToNewConfig {
  target_table: string;
}

// Union type for all operation configs
export type OperationConfig =
  | FilterConfig
  | SelectConfig
  | HeadConfig
  | TailConfig
  | SliceConfig
  | SampleConfig
  | UniqueConfig
  | RenameConfig
  | DropConfig
  | CastConfig
  | WithColumnConfig
  | ReorderConfig
  | SortConfig
  | TopKConfig
  | GroupByConfig
  | PivotConfig
  | UnpivotConfig
  | JoinConfigType
  | ConcatConfig
  | StrLowerConfig
  | StrUpperConfig
  | StrStripConfig
  | StrReplaceConfig
  | StrExtractConfig
  | StrSplitConfig
  | StrContainsConfig
  | StrConcatConfig
  | DtExtractConfig
  | DtTruncateConfig
  | DtOffsetConfig
  | FillNullConfig
  | DropNullsConfig
  | WhenThenConfig
  | WindowConfig
  | RollingConfig
  | ArithmeticConfig
  | ExplodeConfig
  | FlattenConfig
  | SaveToExistingConfig
  | SaveToNewConfig;

// ============================================================================
// Pipeline State
// ============================================================================

export interface ColumnInfo {
  name: string;
  dtype: string;
  nullable?: boolean;
}

export interface PipelineNode {
  id: string;
  type: OperationType;
  config: Record<string, unknown>;
  enabled: boolean;
  position: { x: number; y: number };
  // Computed at runtime
  inputSchema?: ColumnInfo[];
  outputSchema?: ColumnInfo[];
  error?: string | null;
}

export type WranglingEngine = "polars" | "pandas";

export interface PipelineState {
  sourceTable: string | null;
  sessionId: string | null;
  engine: WranglingEngine;
  nodes: PipelineNode[];
  selectedNodeId: string | null;
  sourceSchema: ColumnInfo[];
  previewData: Record<string, unknown[]> | null;
  previewRowCount: number;
  loading: boolean;
  error: string | null;
}

// ============================================================================
// Operation Metadata (for registry)
// ============================================================================

export interface OperationMeta {
  type: OperationType;
  label: string;
  description: string;
  icon: string; // Lucide icon name
  category: OperationCategory;
  phase: 1 | 2; // Implementation phase
  defaultConfig: Record<string, unknown>;
  transformsSchema: boolean;
  requiresColumns?: boolean;
}

// ============================================================================
// Drag and Drop
// ============================================================================

export const PIPELINE_DRAG_TYPES = {
  OPERATION: "pipeline-operation",
  NODE: "pipeline-node",
} as const;

export interface DragOperationData {
  type: typeof PIPELINE_DRAG_TYPES.OPERATION;
  operationType: OperationType;
}

export interface DragNodeData {
  type: typeof PIPELINE_DRAG_TYPES.NODE;
  nodeId: string;
}

export type PipelineDragData = DragOperationData | DragNodeData;

// ============================================================================
// Component Props
// ============================================================================

export interface VisualPipelineRef {
  getOperations: () => Array<{ type: string; config: Record<string, unknown>; enabled: boolean }>;
  setSourceTable: (table: string) => Promise<void>;
  execute: () => Promise<void>;
  clear: () => void;
  getSessionId: () => string | null;
}

export interface VisualPipelineProps {
  onSessionChange?: (sessionId: string | null) => void;
  onPreviewUpdate?: (data: Record<string, unknown[]>, rowCount: number) => void;
}

// ============================================================================
// API Types (for session integration)
// ============================================================================

export interface SessionStartResult {
  session_id: string;
  schema: ColumnInfo[];
  row_count: number;
  data: Record<string, unknown[]>;
}

export interface ExecuteResult {
  schema: ColumnInfo[];
  row_count: number;
  data: Record<string, unknown[]>;
  applied: boolean;
  error?: string;
}
