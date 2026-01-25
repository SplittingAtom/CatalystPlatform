/**
 * Operation Registry
 * Defines metadata for all wrangling operations
 */

import { OperationType, OperationMeta, OperationCategory } from "../types";

// ============================================================================
// Operation Metadata Registry
// ============================================================================

export const OPERATION_REGISTRY: Record<OperationType, OperationMeta> = {
  // -------------------------------------------------------------------------
  // Selection & Filtering (Phase 1)
  // -------------------------------------------------------------------------
  filter: {
    type: "filter",
    label: "Filter",
    description: "Filter rows by condition",
    icon: "Filter",
    category: "selection",
    phase: 1,
    defaultConfig: {
      column: "",
      operator: "eq",
      value: "",
    },
    transformsSchema: false,
    requiresColumns: true,
  },
  select: {
    type: "select",
    label: "Select",
    description: "Select specific columns",
    icon: "Columns",
    category: "selection",
    phase: 1,
    defaultConfig: {
      columns: [],
    },
    transformsSchema: true,
    requiresColumns: true,
  },
  head: {
    type: "head",
    label: "Head",
    description: "Get first N rows",
    icon: "ArrowUpToLine",
    category: "selection",
    phase: 1,
    defaultConfig: {
      n: 10,
    },
    transformsSchema: false,
  },
  tail: {
    type: "tail",
    label: "Tail",
    description: "Get last N rows",
    icon: "ArrowDownToLine",
    category: "selection",
    phase: 1,
    defaultConfig: {
      n: 10,
    },
    transformsSchema: false,
  },
  slice: {
    type: "slice",
    label: "Slice",
    description: "Get rows by offset and length",
    icon: "Scissors",
    category: "selection",
    phase: 2,
    defaultConfig: {
      offset: 0,
      length: 100,
    },
    transformsSchema: false,
  },
  sample: {
    type: "sample",
    label: "Sample",
    description: "Random sample of rows",
    icon: "Shuffle",
    category: "selection",
    phase: 2,
    defaultConfig: {
      n: 100,
      seed: null,
    },
    transformsSchema: false,
  },
  unique: {
    type: "unique",
    label: "Unique",
    description: "Remove duplicate rows",
    icon: "Fingerprint",
    category: "selection",
    phase: 1,
    defaultConfig: {
      columns: null,
      keep: "first",
    },
    transformsSchema: false,
  },

  // -------------------------------------------------------------------------
  // Column Operations (Phase 1)
  // -------------------------------------------------------------------------
  rename: {
    type: "rename",
    label: "Rename",
    description: "Rename columns",
    icon: "Tag",
    category: "column",
    phase: 1,
    defaultConfig: {
      mapping: {},
    },
    transformsSchema: true,
    requiresColumns: true,
  },
  drop: {
    type: "drop",
    label: "Drop",
    description: "Drop columns",
    icon: "Trash2",
    category: "column",
    phase: 1,
    defaultConfig: {
      columns: [],
    },
    transformsSchema: true,
    requiresColumns: true,
  },
  cast: {
    type: "cast",
    label: "Cast",
    description: "Change column data type",
    icon: "ArrowRightLeft",
    category: "column",
    phase: 1,
    defaultConfig: {
      column: "",
      dtype: "string",
    },
    transformsSchema: true,
    requiresColumns: true,
  },
  with_column: {
    type: "with_column",
    label: "Add Column",
    description: "Add or modify column with expression",
    icon: "Plus",
    category: "column",
    phase: 2,
    defaultConfig: {
      name: "",
      expression: "",
    },
    transformsSchema: true,
  },
  reorder: {
    type: "reorder",
    label: "Reorder",
    description: "Reorder columns",
    icon: "GripVertical",
    category: "column",
    phase: 2,
    defaultConfig: {
      columns: [],
    },
    transformsSchema: true,
    requiresColumns: true,
  },

  // -------------------------------------------------------------------------
  // Sorting (Phase 1)
  // -------------------------------------------------------------------------
  sort: {
    type: "sort",
    label: "Sort",
    description: "Sort by columns",
    icon: "ArrowUpDown",
    category: "sorting",
    phase: 1,
    defaultConfig: {
      columns: [],
      descending: false,
      nulls_last: true,
    },
    transformsSchema: false,
    requiresColumns: true,
  },
  top_k: {
    type: "top_k",
    label: "Top K",
    description: "Get top K rows by column",
    icon: "Medal",
    category: "sorting",
    phase: 2,
    defaultConfig: {
      k: 10,
      column: "",
      descending: true,
    },
    transformsSchema: false,
    requiresColumns: true,
  },

  // -------------------------------------------------------------------------
  // Aggregations (Phase 1 for group_by, Phase 2 for pivot/unpivot)
  // -------------------------------------------------------------------------
  group_by: {
    type: "group_by",
    label: "Group By",
    description: "Group and aggregate",
    icon: "Group",
    category: "aggregation",
    phase: 1,
    defaultConfig: {
      group_columns: [],
      aggregations: [],
    },
    transformsSchema: true,
    requiresColumns: true,
  },
  pivot: {
    type: "pivot",
    label: "Pivot",
    description: "Pivot table (wide format)",
    icon: "RotateCw",
    category: "aggregation",
    phase: 2,
    defaultConfig: {
      on: "",
      index: [],
      values: "",
      aggregate: "sum",
    },
    transformsSchema: true,
    requiresColumns: true,
  },
  unpivot: {
    type: "unpivot",
    label: "Unpivot",
    description: "Unpivot/melt (long format)",
    icon: "RotateCcw",
    category: "aggregation",
    phase: 2,
    defaultConfig: {
      on: [],
      index: null,
      variable_name: "variable",
      value_name: "value",
    },
    transformsSchema: true,
    requiresColumns: true,
  },

  // -------------------------------------------------------------------------
  // Joins (Phase 2)
  // -------------------------------------------------------------------------
  join: {
    type: "join",
    label: "Join",
    description: "Join with another table",
    icon: "Merge",
    category: "joins",
    phase: 2,
    defaultConfig: {
      right_table: "",
      left_on: [],
      right_on: [],
      how: "inner",
      suffix: "_right",
    },
    transformsSchema: true,
  },
  concat: {
    type: "concat",
    label: "Concat",
    description: "Concatenate tables",
    icon: "Layers",
    category: "joins",
    phase: 2,
    defaultConfig: {
      tables: [],
      how: "vertical",
    },
    transformsSchema: true,
  },

  // -------------------------------------------------------------------------
  // String Operations (Phase 2)
  // -------------------------------------------------------------------------
  str_lower: {
    type: "str_lower",
    label: "Lowercase",
    description: "Convert to lowercase",
    icon: "CaseLower",
    category: "string",
    phase: 2,
    defaultConfig: {
      column: "",
      output_column: null,
    },
    transformsSchema: true,
    requiresColumns: true,
  },
  str_upper: {
    type: "str_upper",
    label: "Uppercase",
    description: "Convert to uppercase",
    icon: "CaseUpper",
    category: "string",
    phase: 2,
    defaultConfig: {
      column: "",
      output_column: null,
    },
    transformsSchema: true,
    requiresColumns: true,
  },
  str_strip: {
    type: "str_strip",
    label: "Strip",
    description: "Strip whitespace",
    icon: "Eraser",
    category: "string",
    phase: 2,
    defaultConfig: {
      column: "",
      output_column: null,
      characters: null,
    },
    transformsSchema: true,
    requiresColumns: true,
  },
  str_replace: {
    type: "str_replace",
    label: "Replace",
    description: "Replace pattern in string",
    icon: "Replace",
    category: "string",
    phase: 2,
    defaultConfig: {
      column: "",
      pattern: "",
      replacement: "",
      literal: false,
      output_column: null,
    },
    transformsSchema: true,
    requiresColumns: true,
  },
  str_extract: {
    type: "str_extract",
    label: "Extract",
    description: "Extract with regex",
    icon: "FileOutput",
    category: "string",
    phase: 2,
    defaultConfig: {
      column: "",
      pattern: "",
      group_index: 1,
      output_column: null,
    },
    transformsSchema: true,
    requiresColumns: true,
  },
  str_split: {
    type: "str_split",
    label: "Split",
    description: "Split by separator",
    icon: "SplitSquareHorizontal",
    category: "string",
    phase: 2,
    defaultConfig: {
      column: "",
      separator: "",
      output_column: null,
    },
    transformsSchema: true,
    requiresColumns: true,
  },
  str_contains: {
    type: "str_contains",
    label: "Contains",
    description: "Check if contains pattern",
    icon: "Search",
    category: "string",
    phase: 2,
    defaultConfig: {
      column: "",
      pattern: "",
      literal: false,
      output_column: null,
    },
    transformsSchema: true,
    requiresColumns: true,
  },
  str_concat: {
    type: "str_concat",
    label: "Concat Strings",
    description: "Concatenate columns",
    icon: "Link",
    category: "string",
    phase: 2,
    defaultConfig: {
      columns: [],
      separator: "",
      output_column: "",
    },
    transformsSchema: true,
    requiresColumns: true,
  },

  // -------------------------------------------------------------------------
  // DateTime Operations (Phase 2)
  // -------------------------------------------------------------------------
  dt_extract: {
    type: "dt_extract",
    label: "Extract Date Part",
    description: "Extract year, month, day, etc.",
    icon: "CalendarDays",
    category: "datetime",
    phase: 2,
    defaultConfig: {
      column: "",
      component: "year",
      output_column: null,
    },
    transformsSchema: true,
    requiresColumns: true,
  },
  dt_truncate: {
    type: "dt_truncate",
    label: "Truncate Date",
    description: "Truncate to interval",
    icon: "CalendarRange",
    category: "datetime",
    phase: 2,
    defaultConfig: {
      column: "",
      every: "1d",
      output_column: null,
    },
    transformsSchema: true,
    requiresColumns: true,
  },
  dt_offset: {
    type: "dt_offset",
    label: "Offset Date",
    description: "Add/subtract duration",
    icon: "CalendarArrowUp",
    category: "datetime",
    phase: 2,
    defaultConfig: {
      column: "",
      offset: "1d",
      output_column: null,
    },
    transformsSchema: true,
    requiresColumns: true,
  },

  // -------------------------------------------------------------------------
  // Null Handling (Phase 1)
  // -------------------------------------------------------------------------
  fill_null: {
    type: "fill_null",
    label: "Fill Null",
    description: "Fill null values",
    icon: "Pipette",
    category: "null",
    phase: 1,
    defaultConfig: {
      column: "",
      strategy: "value",
      value: null,
      output_column: null,
    },
    transformsSchema: false,
    requiresColumns: true,
  },
  drop_nulls: {
    type: "drop_nulls",
    label: "Drop Nulls",
    description: "Drop rows with nulls",
    icon: "Ban",
    category: "null",
    phase: 2,
    defaultConfig: {
      columns: null,
    },
    transformsSchema: false,
  },

  // -------------------------------------------------------------------------
  // Expressions (Phase 2)
  // -------------------------------------------------------------------------
  when_then: {
    type: "when_then",
    label: "When/Then",
    description: "Conditional logic (CASE WHEN)",
    icon: "GitBranch",
    category: "expression",
    phase: 2,
    defaultConfig: {
      cases: [],
      otherwise: null,
      output_column: "",
    },
    transformsSchema: true,
  },
  window: {
    type: "window",
    label: "Window",
    description: "Window function",
    icon: "LayoutGrid",
    category: "expression",
    phase: 2,
    defaultConfig: {
      column: "",
      function: "sum",
      partition_by: null,
      order_by: null,
      descending: false,
      output_column: "",
    },
    transformsSchema: true,
    requiresColumns: true,
  },
  rolling: {
    type: "rolling",
    label: "Rolling",
    description: "Rolling calculation",
    icon: "Activity",
    category: "expression",
    phase: 2,
    defaultConfig: {
      column: "",
      function: "mean",
      window_size: 3,
      min_periods: null,
      center: false,
      output_column: "",
    },
    transformsSchema: true,
    requiresColumns: true,
  },
  arithmetic: {
    type: "arithmetic",
    label: "Arithmetic",
    description: "Arithmetic expression",
    icon: "Calculator",
    category: "expression",
    phase: 2,
    defaultConfig: {
      expression: "",
      output_column: "",
    },
    transformsSchema: true,
  },

  // -------------------------------------------------------------------------
  // Nested Data (Phase 2)
  // -------------------------------------------------------------------------
  explode: {
    type: "explode",
    label: "Explode",
    description: "Explode list column",
    icon: "Expand",
    category: "nested",
    phase: 2,
    defaultConfig: {
      column: "",
    },
    transformsSchema: true,
    requiresColumns: true,
  },
  flatten: {
    type: "flatten",
    label: "Flatten",
    description: "Flatten struct column",
    icon: "Layers",
    category: "nested",
    phase: 2,
    defaultConfig: {
      column: "",
    },
    transformsSchema: true,
    requiresColumns: true,
  },

  // -------------------------------------------------------------------------
  // Datalake Operations (Phase 1)
  // -------------------------------------------------------------------------
  save_to_existing: {
    type: "save_to_existing",
    label: "Save to Existing Table",
    description: "Save dataframe to existing Iceberg table",
    icon: "Database",
    category: "datalake",
    phase: 1,
    defaultConfig: {
      target_table: "",
      mode: "append",
    },
    transformsSchema: false,
  },
  save_to_new: {
    type: "save_to_new",
    label: "Save to New Table",
    description: "Save dataframe to new Iceberg table",
    icon: "DatabaseZap",
    category: "datalake",
    phase: 1,
    defaultConfig: {
      target_table: "",
    },
    transformsSchema: false,
  },
};

// ============================================================================
// Helper Functions
// ============================================================================

/**
 * Get operations by phase (for progressive implementation)
 */
export function getOperationsByPhase(phase: 1 | 2): OperationMeta[] {
  return Object.values(OPERATION_REGISTRY).filter((op) => op.phase === phase);
}

/**
 * Get operations by category (for palette grouping)
 */
export function getOperationsByCategory(category: OperationCategory): OperationMeta[] {
  return Object.values(OPERATION_REGISTRY).filter((op) => op.category === category);
}

/**
 * Get Phase 1 operations only
 */
export function getPhase1Operations(): OperationMeta[] {
  return getOperationsByPhase(1);
}

/**
 * Get all operations grouped by category
 */
export function getOperationsGroupedByCategory(): Record<OperationCategory, OperationMeta[]> {
  const groups: Record<OperationCategory, OperationMeta[]> = {
    selection: [],
    column: [],
    sorting: [],
    aggregation: [],
    joins: [],
    string: [],
    datetime: [],
    null: [],
    expression: [],
    nested: [],
    datalake: [],
  };

  for (const op of Object.values(OPERATION_REGISTRY)) {
    groups[op.category].push(op);
  }

  return groups;
}

/**
 * Get category display name
 */
export const CATEGORY_LABELS: Record<OperationCategory, string> = {
  selection: "Selection & Filtering",
  column: "Column Operations",
  sorting: "Sorting",
  aggregation: "Aggregation",
  joins: "Joins",
  string: "String Operations",
  datetime: "DateTime Operations",
  null: "Null Handling",
  expression: "Expressions",
  nested: "Nested Data",
  datalake: "Datalake Operations",
};

/**
 * Get operation metadata by type
 */
export function getOperationMeta(type: OperationType): OperationMeta {
  return OPERATION_REGISTRY[type];
}

/**
 * Generate unique node ID
 */
export function generateNodeId(): string {
  return `node-${Date.now()}-${Math.random().toString(36).substring(2, 9)}`;
}
