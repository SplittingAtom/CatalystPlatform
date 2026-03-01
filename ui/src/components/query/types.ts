/**
 * Type definitions for Visual Query Builder
 */

// Catalog tree structure
export interface CatalogTree {
  [catalog: string]: {
    namespaces: {
      [namespace: string]: {
        tables: string[];
        views: string[];
        quality?: "sandbox" | "bronze" | "silver" | "gold";
      };
    };
  };
}

// Extended catalog tree with schema info (for enhanced tree panel)
export interface CatalogTreeWithSchema {
  [catalog: string]: {
    namespaces: {
      [namespace: string]: {
        tables: {
          name: string;
          rowCount?: number;
          schema?: Array<{ name: string; type: string }>;
        }[];
        quality?: "sandbox" | "bronze" | "silver" | "gold";
      };
    };
  };
}

// Column information
export interface ColumnInfo {
  field_id: number;
  name: string;
  type: string;
  nullable: boolean;
}

// Table schema with full metadata
export interface TableSchema {
  catalog: string;
  namespace: string;
  table: string;
  fullName: string;  // "catalog.namespace.table"
  sqlName: string;   // "catalog_namespace_table"
  columns: ColumnInfo[];
}

// Table on the visual canvas
export interface CanvasTable {
  id: string;
  schema: TableSchema;
  position: { x: number; y: number };
  height?: number;
}

// Join type options
export type JoinType = 'INNER' | 'LEFT' | 'RIGHT' | 'FULL';

// Join configuration between two tables
export interface JoinConfig {
  id: string;
  leftTableId: string;
  rightTableId: string;
  leftColumn: string;
  rightColumn: string;
  joinType: JoinType;
}

// Selected column for SELECT clause
export interface SelectedColumn {
  tableId: string;
  column: string;
  alias?: string;
}

// Join suggestion from auto-detection
export interface JoinSuggestion {
  leftTableId: string;
  rightTableId: string;
  leftColumn: string;
  rightColumn: string;
  confidence: 'high' | 'medium' | 'low';
  reason: string;
}

// Filter condition types
export type FilterOperator =
  | "eq" | "ne" | "gt" | "gte" | "lt" | "lte"
  | "contains" | "not_contains" | "starts_with" | "ends_with"
  | "is_null" | "is_not_null"
  | "in" | "not_in"
  | "between";

export type FilterLogic = "AND" | "OR";

export interface FilterCondition {
  id: string;
  tableId: string;
  column: string;
  operator: FilterOperator;
  value: string | number | boolean | null;
  value2?: string | number; // For BETWEEN operator
}

export interface FilterGroup {
  id: string;
  logic: FilterLogic;
  conditions: FilterCondition[];
}

// Sort configuration
export interface SortConfig {
  id: string;
  tableId: string;
  column: string;
  direction: "ASC" | "DESC";
}

// Aggregation configuration
export type AggregateFunction = "COUNT" | "SUM" | "AVG" | "MIN" | "MAX" | "COUNT_DISTINCT";

export interface AggregateColumn {
  id: string;
  tableId: string;
  column: string;
  function: AggregateFunction;
  alias?: string;
}

export interface AggregationConfig {
  enabled: boolean;
  groupByColumns: SelectedColumn[];
  aggregates: AggregateColumn[];
}

// Limit configuration
export interface LimitConfig {
  enabled: boolean;
  value: number;
}

// Visual query state
export interface VisualQueryState {
  tables: CanvasTable[];
  joins: JoinConfig[];
  selectedColumns: SelectedColumn[];
  filters?: FilterGroup;
  sorts?: SortConfig[];
  aggregation?: AggregationConfig;
  limit?: LimitConfig;
}

// Query execution mode
export type QueryMode = 'sql' | 'visual';

// Tree selection types
export type TreeSelectionType = 'none' | 'domain' | 'database' | 'table' | 'view';

export interface TreeSelection {
  type: TreeSelectionType;
  domain?: string;
  database?: string;
  table?: string;
  view?: string;
}

// Drag types for dnd-kit
export const DRAG_TYPES = {
  TABLE: 'table',
  VIEW: 'view',
  COLUMN: 'column',
} as const;

export interface DragTableData {
  type: typeof DRAG_TYPES.TABLE;
  domain: string;
  database: string;
  table: string;
  fullName: string;
}

export interface DragViewData {
  type: typeof DRAG_TYPES.VIEW;
  domain: string;
  database: string;
  view: string;
  fullName: string;
}

export interface DragColumnData {
  type: typeof DRAG_TYPES.COLUMN;
  tableId: string;
  column: string;
}

export type DragData = DragTableData | DragViewData | DragColumnData;
