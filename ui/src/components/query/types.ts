/**
 * Type definitions for Visual Query Builder
 */

// Catalog tree structure
export interface CatalogTree {
  [domain: string]: {
    databases: {
      [database: string]: {
        tables: string[];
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
  domain: string;
  database: string;
  table: string;
  fullName: string;  // "domain.database.table"
  sqlName: string;   // "domain_database_table"
  columns: ColumnInfo[];
}

// Table on the visual canvas
export interface CanvasTable {
  id: string;
  schema: TableSchema;
  position: { x: number; y: number };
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

// Visual query state
export interface VisualQueryState {
  tables: CanvasTable[];
  joins: JoinConfig[];
  selectedColumns: SelectedColumn[];
}

// Query execution mode
export type QueryMode = 'sql' | 'visual';

// Tree selection types
export type TreeSelectionType = 'none' | 'domain' | 'database' | 'table';

export interface TreeSelection {
  type: TreeSelectionType;
  domain?: string;
  database?: string;
  table?: string;
}

// Drag types for dnd-kit
export const DRAG_TYPES = {
  TABLE: 'table',
  COLUMN: 'column',
} as const;

export interface DragTableData {
  type: typeof DRAG_TYPES.TABLE;
  domain: string;
  database: string;
  table: string;
  fullName: string;
}

export interface DragColumnData {
  type: typeof DRAG_TYPES.COLUMN;
  tableId: string;
  column: string;
}

export type DragData = DragTableData | DragColumnData;
