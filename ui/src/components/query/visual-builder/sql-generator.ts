/**
 * SQL Generator
 * Generates SQL from visual query state
 */

import { VisualQueryState, CanvasTable, JoinConfig, SelectedColumn } from "../types";

interface GeneratedSql {
  sql: string;
  warnings: string[];
}

/**
 * Validate and sanitize SQL identifiers (table names, column names).
 * Only allows alphanumeric characters and underscores, must start with letter or underscore.
 * @throws Error if identifier is invalid
 */
function sanitizeIdentifier(name: string): string {
  if (!name || typeof name !== "string") {
    throw new Error("Invalid identifier: empty or not a string");
  }
  // Validate: must start with letter or underscore, followed by letters, numbers, underscores
  if (!/^[a-zA-Z_][a-zA-Z0-9_]*$/.test(name)) {
    throw new Error(`Invalid SQL identifier: "${name}". Only letters, numbers, and underscores are allowed.`);
  }
  return name;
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

    const safeSqlName = sanitizeIdentifier(table.schema.sqlName);
    const safeColumn = sanitizeIdentifier(col.column);
    const columnRef = `${safeSqlName}.${safeColumn}`;
    if (col.alias) {
      const safeAlias = sanitizeIdentifier(col.alias);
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

  const fromClause = `FROM ${sanitizeIdentifier(startTable.schema.sqlName)}`;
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
        const safeJoinedTable = sanitizeIdentifier(joinedTable.schema.sqlName);
        const safeBaseTable = sanitizeIdentifier(baseTable.schema.sqlName);
        const safeLeftCol = sanitizeIdentifier(leftCol);
        const safeRightCol = sanitizeIdentifier(rightCol);
        joinClauses.push(
          `${joinType} ${safeJoinedTable} ON ${safeBaseTable}.${safeLeftCol} = ${safeJoinedTable}.${safeRightCol}`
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
 * Generate SQL from visual query state
 */
export function generateSql(state: VisualQueryState): GeneratedSql {
  const warnings: string[] = [];

  if (state.tables.length === 0) {
    return { sql: "-- No tables selected", warnings: [] };
  }

  // Build SELECT clause
  const selectClause = buildSelectClause(state.selectedColumns, state.tables);

  // Build FROM and JOIN clauses
  const { fromClause, joinClauses, unconnectedTables } = buildJoinClauses(
    state.tables,
    state.joins
  );

  // Add warnings for unconnected tables
  if (unconnectedTables.length > 0) {
    warnings.push(
      `Warning: The following tables are not joined and will be excluded: ${unconnectedTables.join(", ")}`
    );
  }

  // Build full SQL
  const parts = [selectClause, fromClause, ...joinClauses];
  const sql = parts.filter(Boolean).join("\n");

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

  // Check that all join references exist
  const tableIds = new Set(state.tables.map((t) => t.id));
  for (const join of state.joins) {
    if (!tableIds.has(join.leftTableId)) {
      errors.push(`Join references non-existent table: ${join.leftTableId}`);
    }
    if (!tableIds.has(join.rightTableId)) {
      errors.push(`Join references non-existent table: ${join.rightTableId}`);
    }
  }

  // Check that selected columns reference existing tables
  for (const col of state.selectedColumns) {
    if (!tableIds.has(col.tableId)) {
      errors.push(`Selected column references non-existent table: ${col.tableId}`);
    }
  }

  return errors;
}
