/**
 * SQL Generator
 * Generates SQL from visual query state
 */

import {
  VisualQueryState,
  CanvasTable,
  JoinConfig,
  SelectedColumn,
  FilterGroup,
  FilterCondition,
  SortConfig,
  AggregationConfig,
} from "../types";

interface GeneratedSql {
  sql: string;
  warnings: string[];
}

/**
 * Quote a SQL identifier with double quotes.
 * Escapes any embedded double quotes by doubling them.
 */
function quoteIdentifier(name: string): string {
  if (!name || typeof name !== "string") {
    throw new Error("Invalid identifier: empty or not a string");
  }
  // Escape embedded double quotes by doubling them
  const escaped = name.replace(/"/g, '""');
  return `"${escaped}"`;
}

/**
 * Validate and sanitize SQL column names.
 * Only allows alphanumeric characters and underscores, must start with letter or underscore.
 * @throws Error if identifier is invalid
 */
function sanitizeColumnName(name: string): string {
  if (!name || typeof name !== "string") {
    throw new Error("Invalid column name: empty or not a string");
  }
  // Validate: must start with letter or underscore, followed by letters, numbers, underscores
  if (!/^[a-zA-Z_][a-zA-Z0-9_]*$/.test(name)) {
    throw new Error(`Invalid SQL column name: "${name}". Only letters, numbers, and underscores are allowed.`);
  }
  return name;
}

/**
 * Convert Iceberg table name to DuckDB schema.table format.
 * Iceberg: domain.database.table -> DuckDB: domain_database.table
 */
function formatTableName(table: CanvasTable): string {
  const parts = table.schema.fullName.split(".");
  if (parts.length === 3) {
    // domain.database.table -> domain_database.table
    return `${parts[0]}_${parts[1]}.${parts[2]}`;
  }
  // Fallback: quote the full name
  return quoteIdentifier(table.schema.fullName);
}

/**
 * Build the SELECT clause
 */
function buildSelectClause(
  selectedColumns: SelectedColumn[],
  tables: CanvasTable[]
): string {
  if (selectedColumns.length === 0) {
    return "SELECT *";
  }

  const tableMap = new Map(tables.map((t) => [t.id, t]));
  const columns: string[] = [];

  for (const col of selectedColumns) {
    const table = tableMap.get(col.tableId);
    if (!table) continue;

    const tableName = formatTableName(table);
    const safeColumn = sanitizeColumnName(col.column);
    const columnRef = `${tableName}.${safeColumn}`;
    if (col.alias) {
      const safeAlias = sanitizeColumnName(col.alias);
      columns.push(`${columnRef} AS ${safeAlias}`);
    } else {
      columns.push(columnRef);
    }
  }

  return `SELECT ${columns.length > 0 ? columns.join(",\n       ") : "*"}`;
}

/**
 * Build JOIN graph to determine order and relationships
 */
function buildJoinGraph(
  tables: CanvasTable[],
  joins: JoinConfig[]
): Map<string, Set<string>> {
  const graph = new Map<string, Set<string>>();

  // Initialize all tables in graph
  for (const table of tables) {
    graph.set(table.id, new Set());
  }

  // Add edges for each join
  for (const join of joins) {
    graph.get(join.leftTableId)?.add(join.rightTableId);
    graph.get(join.rightTableId)?.add(join.leftTableId);
  }

  return graph;
}

/**
 * Find connected components in the join graph
 */
function findConnectedComponents(
  tables: CanvasTable[],
  graph: Map<string, Set<string>>
): string[][] {
  const visited = new Set<string>();
  const components: string[][] = [];

  function dfs(tableId: string, component: string[]) {
    if (visited.has(tableId)) return;
    visited.add(tableId);
    component.push(tableId);

    const neighbors = graph.get(tableId) || new Set();
    for (const neighbor of neighbors) {
      dfs(neighbor, component);
    }
  }

  for (const table of tables) {
    if (!visited.has(table.id)) {
      const component: string[] = [];
      dfs(table.id, component);
      components.push(component);
    }
  }

  return components;
}

/**
 * Build JOIN clauses in order
 */
function buildJoinClauses(
  tables: CanvasTable[],
  joins: JoinConfig[]
): { fromClause: string; joinClauses: string[]; unconnectedTables: string[] } {
  if (tables.length === 0) {
    return { fromClause: "", joinClauses: [], unconnectedTables: [] };
  }

  const tableMap = new Map(tables.map((t) => [t.id, t]));

  // Filter joins to only include those where both tables exist
  const validJoins = joins.filter(
    (join) => tableMap.has(join.leftTableId) && tableMap.has(join.rightTableId)
  );

  const joinMap = new Map<string, JoinConfig>();

  // Create a map for quick join lookup
  for (const join of validJoins) {
    const key1 = `${join.leftTableId}-${join.rightTableId}`;
    const key2 = `${join.rightTableId}-${join.leftTableId}`;
    joinMap.set(key1, join);
    joinMap.set(key2, join);
  }

  const graph = buildJoinGraph(tables, validJoins);
  const components = findConnectedComponents(tables, graph);

  // Start with the first table of the largest component
  const mainComponent = components.sort((a, b) => b.length - a.length)[0];
  const startTableId = mainComponent[0];
  const startTable = tableMap.get(startTableId);

  // Safety check - should never happen but prevents crashes
  if (!startTable) {
    return { fromClause: "", joinClauses: [], unconnectedTables: [] };
  }

  const fromClause = `FROM ${formatTableName(startTable)}`;
  const joinClauses: string[] = [];
  const visited = new Set<string>([startTableId]);
  const queue = [startTableId];

  // BFS to build join clauses
  while (queue.length > 0) {
    const currentId = queue.shift()!;
    const neighbors = graph.get(currentId) || new Set();

    for (const neighborId of neighbors) {
      if (visited.has(neighborId)) continue;
      visited.add(neighborId);

      const neighborTable = tableMap.get(neighborId);
      if (!neighborTable) continue; // Skip if table not found

      const joinKey = `${currentId}-${neighborId}`;
      const join = joinMap.get(joinKey);

      if (join) {
        const leftTable = tableMap.get(join.leftTableId);
        const rightTable = tableMap.get(join.rightTableId);

        // Skip if either table is missing
        if (!leftTable || !rightTable) continue;

        // Determine which table is the one being joined
        let joinedTable: CanvasTable;
        let baseTable: CanvasTable;
        let leftCol: string;
        let rightCol: string;

        if (neighborId === join.rightTableId) {
          joinedTable = rightTable;
          baseTable = leftTable;
          leftCol = join.leftColumn;
          rightCol = join.rightColumn;
        } else {
          joinedTable = leftTable;
          baseTable = rightTable;
          leftCol = join.rightColumn;
          rightCol = join.leftColumn;
        }

        const joinType = join.joinType === "INNER" ? "JOIN" : `${join.joinType} JOIN`;
        const joinedTableName = formatTableName(joinedTable);
        const baseTableName = formatTableName(baseTable);
        const safeLeftCol = sanitizeColumnName(leftCol);
        const safeRightCol = sanitizeColumnName(rightCol);
        joinClauses.push(
          `${joinType} ${joinedTableName} ON ${baseTableName}.${safeLeftCol} = ${joinedTableName}.${safeRightCol}`
        );
      }

      queue.push(neighborId);
    }
  }

  // Find tables not connected to main component
  const unconnectedTables: string[] = [];
  for (const component of components) {
    if (component[0] !== startTableId) {
      for (const tableId of component) {
        const table = tableMap.get(tableId);
        if (table) {
          unconnectedTables.push(table.schema.fullName);
        }
      }
    }
  }

  return { fromClause, joinClauses, unconnectedTables };
}

/**
 * Format a value for SQL
 */
function formatValue(value: unknown): string {
  if (value === null || value === undefined) return "NULL";
  if (typeof value === "number") return String(value);
  if (typeof value === "boolean") return value ? "TRUE" : "FALSE";
  // Escape single quotes and wrap in quotes
  return `'${String(value).replace(/'/g, "''")}'`;
}

/**
 * Build WHERE clause from filter group
 */
function buildWhereClause(filters: FilterGroup | undefined, tables: CanvasTable[]): string {
  if (!filters || filters.conditions.length === 0) return "";

  const tableMap = new Map(tables.map((t) => [t.id, t]));

  const clauses = filters.conditions
    .map((cond) => {
      const table = tableMap.get(cond.tableId);
      if (!table) return null;

      const tableName = formatTableName(table);
      const safeColumn = sanitizeColumnName(cond.column);
      const columnRef = `${tableName}.${safeColumn}`;

      switch (cond.operator) {
        case "eq":
          return `${columnRef} = ${formatValue(cond.value)}`;
        case "ne":
          return `${columnRef} != ${formatValue(cond.value)}`;
        case "gt":
          return `${columnRef} > ${formatValue(cond.value)}`;
        case "gte":
          return `${columnRef} >= ${formatValue(cond.value)}`;
        case "lt":
          return `${columnRef} < ${formatValue(cond.value)}`;
        case "lte":
          return `${columnRef} <= ${formatValue(cond.value)}`;
        case "contains":
          return `${columnRef} LIKE ${formatValue(`%${cond.value}%`)}`;
        case "not_contains":
          return `${columnRef} NOT LIKE ${formatValue(`%${cond.value}%`)}`;
        case "starts_with":
          return `${columnRef} LIKE ${formatValue(`${cond.value}%`)}`;
        case "ends_with":
          return `${columnRef} LIKE ${formatValue(`%${cond.value}`)}`;
        case "is_null":
          return `${columnRef} IS NULL`;
        case "is_not_null":
          return `${columnRef} IS NOT NULL`;
        case "in": {
          const values = String(cond.value)
            .split(",")
            .map((v) => formatValue(v.trim()));
          return `${columnRef} IN (${values.join(", ")})`;
        }
        case "not_in": {
          const values = String(cond.value)
            .split(",")
            .map((v) => formatValue(v.trim()));
          return `${columnRef} NOT IN (${values.join(", ")})`;
        }
        case "between":
          return `${columnRef} BETWEEN ${formatValue(cond.value)} AND ${formatValue(cond.value2)}`;
        default:
          return null;
      }
    })
    .filter(Boolean);

  if (clauses.length === 0) return "";

  return `WHERE ${clauses.join(`\n  ${filters.logic} `)}`;
}

/**
 * Build ORDER BY clause from sort configs
 */
function buildOrderByClause(sorts: SortConfig[] | undefined, tables: CanvasTable[]): string {
  if (!sorts || sorts.length === 0) return "";

  const tableMap = new Map(tables.map((t) => [t.id, t]));

  const clauses = sorts
    .map((sort) => {
      const table = tableMap.get(sort.tableId);
      if (!table) return null;

      const tableName = formatTableName(table);
      const safeColumn = sanitizeColumnName(sort.column);
      return `${tableName}.${safeColumn} ${sort.direction}`;
    })
    .filter(Boolean);

  if (clauses.length === 0) return "";

  return `ORDER BY ${clauses.join(", ")}`;
}

/**
 * Build GROUP BY clause and modify SELECT for aggregation
 */
function buildAggregationClauses(
  aggregation: AggregationConfig | undefined,
  tables: CanvasTable[],
  selectedColumns: SelectedColumn[]
): { selectClause: string | null; groupByClause: string } {
  if (!aggregation || !aggregation.enabled) {
    return { selectClause: null, groupByClause: "" };
  }

  const tableMap = new Map(tables.map((t) => [t.id, t]));
  const selectParts: string[] = [];
  const addedColumns = new Set<string>(); // Track added columns to avoid duplicates

  // Helper to create a unique key for a column
  const columnKey = (tableId: string, column: string) => `${tableId}::${column}`;

  // First, add ALL selected columns (preserving user's selection order)
  for (const col of selectedColumns) {
    const key = columnKey(col.tableId, col.column);
    if (addedColumns.has(key)) continue;

    const table = tableMap.get(col.tableId);
    if (!table) continue;

    const tableName = formatTableName(table);
    const safeColumn = sanitizeColumnName(col.column);
    const columnRef = `${tableName}.${safeColumn}`;

    if (col.alias) {
      const safeAlias = sanitizeColumnName(col.alias);
      selectParts.push(`${columnRef} AS ${safeAlias}`);
    } else {
      selectParts.push(columnRef);
    }
    addedColumns.add(key);
  }

  // Then add any group by columns not already in selected columns
  for (const col of aggregation.groupByColumns) {
    const key = columnKey(col.tableId, col.column);
    if (addedColumns.has(key)) continue;

    const table = tableMap.get(col.tableId);
    if (!table) continue;

    const tableName = formatTableName(table);
    const safeColumn = sanitizeColumnName(col.column);
    selectParts.push(`${tableName}.${safeColumn}`);
    addedColumns.add(key);
  }

  // Add aggregate functions to select
  for (const agg of aggregation.aggregates) {
    const table = tableMap.get(agg.tableId);
    if (!table) continue;

    const tableName = formatTableName(table);
    const safeColumn = sanitizeColumnName(agg.column);
    const columnRef = `${tableName}.${safeColumn}`;

    let aggExpr: string;
    switch (agg.function) {
      case "COUNT":
        aggExpr = `COUNT(${columnRef})`;
        break;
      case "COUNT_DISTINCT":
        aggExpr = `COUNT(DISTINCT ${columnRef})`;
        break;
      case "SUM":
        aggExpr = `SUM(${columnRef})`;
        break;
      case "AVG":
        aggExpr = `AVG(${columnRef})`;
        break;
      case "MIN":
        aggExpr = `MIN(${columnRef})`;
        break;
      case "MAX":
        aggExpr = `MAX(${columnRef})`;
        break;
      default:
        continue;
    }

    if (agg.alias) {
      const safeAlias = sanitizeColumnName(agg.alias);
      aggExpr += ` AS ${safeAlias}`;
    }

    selectParts.push(aggExpr);
  }

  const selectClause = selectParts.length > 0 ? `SELECT ${selectParts.join(",\n       ")}` : null;

  // Build GROUP BY
  const groupByParts = aggregation.groupByColumns
    .map((col) => {
      const table = tableMap.get(col.tableId);
      if (!table) return null;

      const tableName = formatTableName(table);
      const safeColumn = sanitizeColumnName(col.column);
      return `${tableName}.${safeColumn}`;
    })
    .filter(Boolean);

  const groupByClause = groupByParts.length > 0 ? `GROUP BY ${groupByParts.join(", ")}` : "";

  return { selectClause, groupByClause };
}

/**
 * Generate SQL from visual query state
 */
export function generateSql(state: VisualQueryState): GeneratedSql {
  const warnings: string[] = [];

  if (state.tables.length === 0) {
    return { sql: "-- No tables selected", warnings: [] };
  }

  // Check for aggregation mode
  const { selectClause: aggSelectClause, groupByClause } = buildAggregationClauses(
    state.aggregation,
    state.tables,
    state.selectedColumns
  );

  // Build SELECT clause (use aggregation select if enabled, otherwise normal)
  const selectClause = aggSelectClause || buildSelectClause(state.selectedColumns, state.tables);

  // Build FROM and JOIN clauses
  const { fromClause, joinClauses, unconnectedTables } = buildJoinClauses(
    state.tables,
    state.joins
  );

  // Build WHERE clause
  const whereClause = buildWhereClause(state.filters, state.tables);

  // Build ORDER BY clause
  const orderByClause = buildOrderByClause(state.sorts, state.tables);

  // Add warnings for unconnected tables
  if (unconnectedTables.length > 0) {
    warnings.push(
      `Warning: The following tables are not joined and will be excluded: ${unconnectedTables.join(", ")}`
    );
  }

  // Build full SQL
  const parts = [
    selectClause,
    fromClause,
    ...joinClauses,
    whereClause,
    groupByClause,
    orderByClause,
  ].filter(Boolean);

  const sql = parts.join("\n");

  return { sql, warnings };
}

/**
 * Generate SQL with optional LIMIT clause
 */
export function generateSqlWithLimit(state: VisualQueryState, limit?: number): GeneratedSql {
  const result = generateSql(state);

  if (limit && limit > 0) {
    result.sql += `\nLIMIT ${limit}`;
  }

  return result;
}

/**
 * Validate the visual query state
 * Note: Invalid joins and column references are silently ignored by the SQL generator,
 * so we don't report them as errors here. They may exist temporarily due to timing issues.
 */
export function validateVisualQuery(state: VisualQueryState): string[] {
  const errors: string[] = [];

  if (state.tables.length === 0) {
    errors.push("At least one table is required");
    return errors;
  }

  // Check for duplicate tables
  const tableNames = state.tables.map((t) => t.schema.fullName);
  const uniqueNames = new Set(tableNames);
  if (uniqueNames.size !== tableNames.length) {
    errors.push("Duplicate tables are not allowed");
  }

  // Note: We don't validate join references or column references here because:
  // 1. The SQL generator already filters out invalid joins/columns
  // 2. There can be timing issues where references are temporarily stale
  // 3. Invalid references don't affect query execution (they're just ignored)

  return errors;
}
