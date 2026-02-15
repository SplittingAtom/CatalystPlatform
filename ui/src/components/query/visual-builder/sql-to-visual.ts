/**
 * SQL-to-Visual Parser
 * Parses SQL strings into an intermediate representation
 * that can be mapped to VisualQueryState.
 *
 * Uses node-sql-parser (already a project dependency) to parse SQL into an AST,
 * then maps the AST clauses to structured data.
 */

import { Parser } from "node-sql-parser";
import type {
  FilterOperator,
  FilterLogic,
  JoinType,
  AggregateFunction,
} from "../types";

// ── Intermediate types ──────────────────────────────────────────────

export interface ParsedTable {
  catalog: string;
  namespace: string;
  table: string;
  alias?: string;
}

export interface ParsedJoin {
  table: ParsedTable;
  joinType: JoinType;
  leftTable: string; // fullName of left table
  leftColumn: string;
  rightTable: string; // fullName of right table
  rightColumn: string;
}

export interface ParsedColumn {
  tableFullName: string; // resolved full table name
  column: string;
  alias?: string;
}

export interface ParsedAggregate {
  tableFullName: string;
  column: string;
  function: AggregateFunction;
  alias?: string;
}

export interface ParsedFilter {
  tableFullName: string;
  column: string;
  operator: FilterOperator;
  value: string | number | boolean | null;
  value2?: string | number;
}

export interface ParsedSort {
  tableFullName: string;
  column: string;
  direction: "ASC" | "DESC";
}

export interface ParsedVisualQuery {
  tables: ParsedTable[];
  joins: ParsedJoin[];
  selectedColumns: ParsedColumn[];
  aggregates: ParsedAggregate[];
  groupByColumns: ParsedColumn[];
  filters: ParsedFilter[];
  filterLogic: FilterLogic;
  sorts: ParsedSort[];
  warnings: string[];
}

// ── Singleton parser ────────────────────────────────────────────────

const parser = new Parser();

// ── Helpers ─────────────────────────────────────────────────────────

/**
 * Recursively flatten a binary_expr tree with "." operators into leaf values.
 *
 * node-sql-parser v5 with PostgreSQL mode produces nested trees for multi-part refs:
 *   baseball.mlb.batting.player_id →
 *   { type: "binary_expr", operator: ".",
 *     left: { type: "binary_expr", operator: ".",
 *       left: { type: "binary_expr", operator: ".", left: "baseball", right: "mlb" },
 *       right: { type: "default", value: "batting" } },
 *     right: { type: "default", value: "player_id" } }
 */
function flattenDotExpr(expr: unknown): string[] {
  if (!expr || typeof expr !== "object") {
    if (typeof expr === "string") return [expr];
    if (typeof expr === "number") return [String(expr)];
    return [];
  }

  const node = expr as Record<string, unknown>;

  // Binary expr with "." operator - recurse both sides
  if (node.type === "binary_expr" && node.operator === ".") {
    return [...flattenDotExpr(node.left), ...flattenDotExpr(node.right)];
  }

  // { type: "default", value: "something" }
  if (node.value !== undefined) {
    return [String(node.value)];
  }

  return [];
}

/**
 * Resolve a column_ref AST node into { tableFullName, column }.
 *
 * Handles two formats produced by node-sql-parser v5:
 * 1. Flat: { type: "column_ref", db, schema, table, column: "name" | { expr: { value } } }
 * 2. Nested: { type: "column_ref", column: { expr: binary_expr(".", ...) } }
 *    where the entire catalog.namespace.table.column path is in the nested tree.
 */
function resolveColumnRef(
  node: Record<string, unknown>,
  aliasMap: Map<string, ParsedTable>,
  defaultTable: ParsedTable | undefined,
  warnings: string[]
): { tableFullName: string; column: string } | null {
  // ── Check for nested binary_expr column (4-part refs) ──
  // node-sql-parser v5 encodes multi-part column refs as nested binary_expr with "."
  if (node.column && typeof node.column === "object") {
    const col = node.column as Record<string, unknown>;
    if (col.expr && typeof col.expr === "object") {
      const colExpr = col.expr as Record<string, unknown>;

      if (colExpr.type === "binary_expr" && colExpr.operator === ".") {
        const parts = flattenDotExpr(colExpr);

        if (parts.length >= 4) {
          // catalog.namespace.table.column
          const columnName = parts[parts.length - 1];
          const fullName = parts.slice(0, parts.length - 1).join(".");
          return { tableFullName: fullName, column: columnName };
        }
        if (parts.length === 3) {
          // namespace.table.column OR alias.table.column
          const columnName = parts[2];
          const tableRef = `${parts[0]}.${parts[1]}`;
          const resolved = aliasMap.get(parts[0]);
          if (resolved) {
            return {
              tableFullName: `${resolved.catalog}.${resolved.namespace}.${resolved.table}`,
              column: columnName,
            };
          }
          return { tableFullName: tableRef, column: columnName };
        }
        if (parts.length === 2) {
          // table.column or alias.column
          const columnName = parts[1];
          const tableOrAlias = parts[0];
          const resolved = aliasMap.get(tableOrAlias);
          if (resolved) {
            return {
              tableFullName: `${resolved.catalog}.${resolved.namespace}.${resolved.table}`,
              column: columnName,
            };
          }
          if (defaultTable) {
            return {
              tableFullName: `${defaultTable.catalog}.${defaultTable.namespace}.${defaultTable.table}`,
              column: columnName,
            };
          }
          return { tableFullName: tableOrAlias, column: columnName };
        }
        if (parts.length === 1) {
          // Just a column name in a weird wrapper
          if (defaultTable) {
            return {
              tableFullName: `${defaultTable.catalog}.${defaultTable.namespace}.${defaultTable.table}`,
              column: parts[0],
            };
          }
        }

        warnings.push(`Could not resolve column reference with parts: ${parts.join(".")}`);
        return null;
      }

      // Non-dot expr in column (simple { expr: { value: "name" } })
      const columnName = String(colExpr.value ?? "");
      if (!columnName) return null;
      return resolveSimpleColumnRef(node, columnName, aliasMap, defaultTable, warnings);
    }

    // { column: { value: "name" } }
    const columnName = String(col.value ?? "");
    if (!columnName) return null;
    return resolveSimpleColumnRef(node, columnName, aliasMap, defaultTable, warnings);
  }

  // Simple string column
  if (typeof node.column === "string") {
    if (node.column === "*") return null; // star ref
    return resolveSimpleColumnRef(node, node.column, aliasMap, defaultTable, warnings);
  }

  return null;
}

/**
 * Resolve a column ref using the flat db/schema/table fields on the node.
 */
function resolveSimpleColumnRef(
  node: Record<string, unknown>,
  columnName: string,
  aliasMap: Map<string, ParsedTable>,
  defaultTable: ParsedTable | undefined,
  warnings: string[]
): { tableFullName: string; column: string } | null {
  // Four-part: db.schema.table.column
  if (node.db && node.schema && node.table) {
    const fullName = `${node.db}.${node.schema}.${node.table}`;
    return { tableFullName: fullName, column: columnName };
  }

  // Three-part: schema.table.column → catalog.namespace.table in Catalyst
  if (node.schema && node.table) {
    const alias = String(node.schema);
    const resolved = aliasMap.get(alias);
    if (resolved) {
      return { tableFullName: `${resolved.catalog}.${resolved.namespace}.${resolved.table}`, column: columnName };
    }
    return { tableFullName: `${node.schema}.${node.table}`, column: columnName };
  }

  // Two-part: table.column or alias.column
  if (node.table) {
    const tableOrAlias = String(node.table);
    const resolved = aliasMap.get(tableOrAlias);
    if (resolved) {
      return { tableFullName: `${resolved.catalog}.${resolved.namespace}.${resolved.table}`, column: columnName };
    }
    return { tableFullName: tableOrAlias, column: columnName };
  }

  // No table qualifier - use default table
  if (defaultTable) {
    return {
      tableFullName: `${defaultTable.catalog}.${defaultTable.namespace}.${defaultTable.table}`,
      column: columnName,
    };
  }

  warnings.push(`Could not resolve table for column "${columnName}"`);
  return null;
}

/**
 * Extract a ParsedTable from an AST FROM entry.
 */
function extractTableRef(entry: Record<string, unknown>): ParsedTable | null {
  const db = entry.db ? String(entry.db) : "";
  const schema = entry.schema ? String(entry.schema) : "";
  const table = entry.table ? String(entry.table) : "";
  const alias = entry.as ? String(entry.as) : undefined;

  if (!table) return null;

  // Catalyst uses catalog.namespace.table
  // AST maps: db=catalog, schema=namespace, table=table
  return {
    catalog: db,
    namespace: schema,
    table,
    alias,
  };
}

/**
 * Map AST join type string to our JoinType.
 */
function mapJoinType(astJoinType: string): JoinType {
  const normalized = astJoinType.toUpperCase().replace(/\s+/g, " ").trim();
  if (normalized.includes("LEFT")) return "LEFT";
  if (normalized.includes("RIGHT")) return "RIGHT";
  if (normalized.includes("FULL")) return "FULL";
  if (normalized.includes("CROSS")) return "INNER"; // fallback for CROSS
  return "INNER";
}

/**
 * Map AST WHERE binary operators to FilterOperator.
 */
function mapWhereOperator(
  operator: string,
  value: unknown
): { op: FilterOperator; invertedLike?: boolean } | null {
  const op = operator.toUpperCase().trim();
  switch (op) {
    case "=":
      return { op: "eq" };
    case "!=":
    case "<>":
      return { op: "ne" };
    case ">":
      return { op: "gt" };
    case ">=":
      return { op: "gte" };
    case "<":
      return { op: "lt" };
    case "<=":
      return { op: "lte" };
    case "LIKE":
    case "NOT LIKE": {
      const likeVal = typeof value === "string" ? value : String(value ?? "");
      const isNot = op === "NOT LIKE";
      if (likeVal.startsWith("%") && likeVal.endsWith("%") && likeVal.length > 2) {
        return { op: isNot ? "not_contains" : "contains" };
      }
      if (likeVal.endsWith("%") && !likeVal.startsWith("%")) {
        // No "not_starts_with" in FilterOperator, fall back to not_contains
        return { op: isNot ? "not_contains" : "starts_with" };
      }
      if (likeVal.startsWith("%") && !likeVal.endsWith("%")) {
        // No "not_ends_with" in FilterOperator, fall back to not_contains
        return { op: isNot ? "not_contains" : "ends_with" };
      }
      return { op: isNot ? "not_contains" : "contains" };
    }
    case "IS":
      return { op: "is_null" };
    case "IS NOT":
      return { op: "is_not_null" };
    case "IN":
      return { op: "in" };
    case "NOT IN":
      return { op: "not_in" };
    case "BETWEEN":
      return { op: "between" };
    case "NOT BETWEEN":
      return { op: "between" }; // we can't invert, just approximate
    default:
      return null;
  }
}

/**
 * Extract a literal value from an AST value node.
 */
function extractValue(node: unknown): string | number | boolean | null {
  if (node === null || node === undefined) return null;
  if (typeof node === "string") return node;
  if (typeof node === "number") return node;
  if (typeof node === "boolean") return node;

  const obj = node as Record<string, unknown>;
  if (obj.type === "null" || obj.value === null) return null;
  if (obj.type === "bool") return Boolean(obj.value);
  if (obj.type === "number" || obj.type === "single_quote_string" || obj.type === "string" || obj.type === "double_quote_string") {
    return obj.value as string | number;
  }
  if (obj.value !== undefined) return obj.value as string | number;
  return String(node);
}

/**
 * Strip LIKE wildcards from a value to get the plain filter value.
 */
function stripLikeWildcards(value: string): string {
  let result = value;
  if (result.startsWith("%")) result = result.slice(1);
  if (result.endsWith("%")) result = result.slice(0, -1);
  return result;
}

/**
 * Recursively flatten WHERE clause AST into filter conditions.
 * Returns [conditions, outermost logic operator].
 */
function flattenWhere(
  node: Record<string, unknown>,
  aliasMap: Map<string, ParsedTable>,
  defaultTable: ParsedTable | undefined,
  warnings: string[]
): { filters: ParsedFilter[]; logic: FilterLogic } {
  if (!node) return { filters: [], logic: "AND" };

  const type = String(node.type ?? "");

  if (type === "binary_expr") {
    const operator = String(node.operator ?? "").toUpperCase();

    // Logical operators (AND / OR)
    if (operator === "AND" || operator === "OR") {
      const left = flattenWhere(
        node.left as Record<string, unknown>,
        aliasMap,
        defaultTable,
        warnings
      );
      const right = flattenWhere(
        node.right as Record<string, unknown>,
        aliasMap,
        defaultTable,
        warnings
      );

      // Warn about mixed AND/OR (Visual Builder only supports a single logic)
      if (
        left.filters.length > 0 && right.filters.length > 0 &&
        left.logic !== operator && left.filters.length > 1
      ) {
        warnings.push("Mixed AND/OR conditions detected; Visual Builder uses a single logic operator");
      }

      return {
        filters: [...left.filters, ...right.filters],
        logic: operator as FilterLogic,
      };
    }

    // Comparison operators
    const leftNode = node.left as Record<string, unknown>;
    const rightNode = node.right as Record<string, unknown>;

    if (!leftNode || leftNode.type !== "column_ref") {
      return { filters: [], logic: "AND" };
    }

    const resolved = resolveColumnRef(leftNode, aliasMap, defaultTable, warnings);
    if (!resolved) return { filters: [], logic: "AND" };

    // Handle IS NULL / IS NOT NULL
    if (operator === "IS" || operator === "IS NOT") {
      if (rightNode && (rightNode as Record<string, unknown>).type === "null") {
        return {
          filters: [{
            tableFullName: resolved.tableFullName,
            column: resolved.column,
            operator: operator === "IS" ? "is_null" : "is_not_null",
            value: null,
          }],
          logic: "AND",
        };
      }
    }

    // Handle IN / NOT IN
    if (operator === "IN" || operator === "NOT IN") {
      const exprList = rightNode as Record<string, unknown>;
      let values: string[] = [];
      if (exprList && exprList.type === "expr_list" && Array.isArray(exprList.value)) {
        values = (exprList.value as unknown[]).map((v) => String(extractValue(v) ?? ""));
      }
      return {
        filters: [{
          tableFullName: resolved.tableFullName,
          column: resolved.column,
          operator: operator === "IN" ? "in" : "not_in",
          value: values.join(","),
        }],
        logic: "AND",
      };
    }

    // Handle BETWEEN
    if (operator === "BETWEEN" || operator === "NOT BETWEEN") {
      if (operator === "NOT BETWEEN") {
        warnings.push("NOT BETWEEN was approximated as BETWEEN (Visual Builder limitation)");
      }
      const rightExpr = rightNode as Record<string, unknown>;
      let val1: string | number | null = null;
      let val2: string | number | null = null;
      if (rightExpr && rightExpr.type === "expr_list" && Array.isArray(rightExpr.value)) {
        const vals = rightExpr.value as unknown[];
        if (vals.length >= 2) {
          val1 = extractValue(vals[0]) as string | number | null;
          val2 = extractValue(vals[1]) as string | number | null;
        }
      }
      return {
        filters: [{
          tableFullName: resolved.tableFullName,
          column: resolved.column,
          operator: "between",
          value: val1,
          value2: val2 as string | number | undefined,
        }],
        logic: "AND",
      };
    }

    // Handle LIKE / NOT LIKE
    if (operator === "LIKE" || operator === "NOT LIKE") {
      const rawValue = extractValue(rightNode);
      const strValue = String(rawValue ?? "");
      const mapping = mapWhereOperator(operator, strValue);
      if (!mapping) return { filters: [], logic: "AND" };

      return {
        filters: [{
          tableFullName: resolved.tableFullName,
          column: resolved.column,
          operator: mapping.op,
          value: stripLikeWildcards(strValue),
        }],
        logic: "AND",
      };
    }

    // Standard comparison
    const mapping = mapWhereOperator(operator, null);
    if (!mapping) {
      warnings.push(`Unsupported WHERE operator: ${operator}`);
      return { filters: [], logic: "AND" };
    }

    const value = extractValue(rightNode);
    return {
      filters: [{
        tableFullName: resolved.tableFullName,
        column: resolved.column,
        operator: mapping.op,
        value,
      }],
      logic: "AND",
    };
  }

  return { filters: [], logic: "AND" };
}

// ── Main parser ─────────────────────────────────────────────────────

/**
 * Parse a SQL string into a structured intermediate representation
 * suitable for mapping to VisualQueryState.
 *
 * @throws Error if SQL cannot be parsed at all
 */
export function parseSqlToVisual(sql: string): ParsedVisualQuery {
  const warnings: string[] = [];
  const trimmed = sql.trim();

  if (!trimmed) {
    throw new Error("Empty SQL statement");
  }

  // Parse the SQL into AST
  let astResult: unknown;
  try {
    astResult = parser.astify(trimmed, { database: "PostgreSQL" });
  } catch (err) {
    throw new Error(`SQL parse error: ${(err as Error).message}`);
  }

  // Handle multiple statements - take the first SELECT
  let ast: Record<string, unknown>;
  if (Array.isArray(astResult)) {
    const selectAst = astResult.find(
      (a) => a && typeof a === "object" && (a as Record<string, unknown>).type === "select"
    );
    if (!selectAst) {
      throw new Error("Only SELECT statements can be loaded into the Visual Builder");
    }
    if (astResult.length > 1) {
      warnings.push("Multiple statements found; only the first SELECT was parsed");
    }
    ast = selectAst as Record<string, unknown>;
  } else if (astResult && typeof astResult === "object") {
    ast = astResult as Record<string, unknown>;
  } else {
    throw new Error("Unexpected parse result");
  }

  // Verify it's a SELECT
  if (ast.type !== "select") {
    throw new Error("Only SELECT statements can be loaded into the Visual Builder");
  }

  // Check for unsupported constructs
  if (ast.union) {
    throw new Error("UNION / INTERSECT / EXCEPT queries are not supported in the Visual Builder");
  }
  if (ast.having) {
    warnings.push("HAVING clause is not supported in the Visual Builder and was ignored");
  }
  if (ast.window) {
    warnings.push("Window functions are not supported in the Visual Builder and were ignored");
  }
  if (ast.with) {
    warnings.push("CTEs (WITH clause) are not supported in the Visual Builder and were ignored");
  }

  // ── Parse FROM / JOIN ──

  const fromEntries = ast.from as Record<string, unknown>[] | undefined;
  const tables: ParsedTable[] = [];
  const joins: ParsedJoin[] = [];
  const aliasMap = new Map<string, ParsedTable>();

  if (fromEntries && Array.isArray(fromEntries)) {
    for (const entry of fromEntries) {
      // Check for subquery
      if (entry.expr && (entry.expr as Record<string, unknown>).type === "select") {
        warnings.push("Subqueries in FROM are not supported and were skipped");
        continue;
      }

      const tableRef = extractTableRef(entry);
      if (!tableRef) continue;

      // If this is missing catalog/namespace parts, it can't map to Visual Builder
      if (!tableRef.catalog || !tableRef.namespace) {
        warnings.push(
          `Table "${tableRef.table}" needs full catalog.namespace.table format; skipped`
        );
        continue;
      }

      const fullName = `${tableRef.catalog}.${tableRef.namespace}.${tableRef.table}`;

      // Register alias
      if (tableRef.alias) {
        aliasMap.set(tableRef.alias, tableRef);
      }
      // Also register by table name and full name
      aliasMap.set(tableRef.table, tableRef);
      aliasMap.set(fullName, tableRef);

      // Check if this is a JOIN entry
      const joinKind = entry.join as string | undefined;
      if (joinKind) {
        const joinType = mapJoinType(joinKind);

        // Handle CROSS JOIN (no ON clause)
        const onClause = entry.on as Record<string, unknown> | undefined;
        if (!onClause) {
          warnings.push(`CROSS JOIN on "${fullName}" skipped (no ON clause)`);
          tables.push(tableRef);
          continue;
        }

        // Parse ON clause (expects: left_column = right_column)
        if (onClause.type === "binary_expr" && String(onClause.operator) === "=") {
          const leftRef = onClause.left as Record<string, unknown>;
          const rightRef = onClause.right as Record<string, unknown>;

          if (leftRef?.type === "column_ref" && rightRef?.type === "column_ref") {
            const leftResolved = resolveColumnRef(leftRef, aliasMap, undefined, warnings);
            const rightResolved = resolveColumnRef(rightRef, aliasMap, undefined, warnings);

            if (leftResolved && rightResolved) {
              tables.push(tableRef);
              joins.push({
                table: tableRef,
                joinType,
                leftTable: leftResolved.tableFullName,
                leftColumn: leftResolved.column,
                rightTable: rightResolved.tableFullName,
                rightColumn: rightResolved.column,
              });
              continue;
            }
          }
        }

        // Complex ON clause (multiple conditions)
        warnings.push(`Complex JOIN condition on "${fullName}" simplified to first equality`);
        tables.push(tableRef);
      } else {
        // FROM table (no join)
        tables.push(tableRef);
      }
    }
  }

  const defaultTable = tables.length > 0 ? tables[0] : undefined;

  // ── Parse SELECT columns ──

  const selectedColumns: ParsedColumn[] = [];
  const aggregates: ParsedAggregate[] = [];
  const astColumns = ast.columns as unknown;

  if (astColumns === "*" || astColumns === "star") {
    // SELECT * - leave selectedColumns empty (VB treats this as "all")
  } else if (Array.isArray(astColumns)) {
    for (const colEntry of astColumns) {
      const col = colEntry as Record<string, unknown>;
      const expr = col.expr as Record<string, unknown>;
      const alias = col.as
        ? String(col.as)
        : undefined;

      if (!expr) continue;

      // Check for aggregate function
      if (expr.type === "aggr_func") {
        const aggrName = String(expr.name ?? "").toUpperCase();
        const aggrArgs = expr.args as Record<string, unknown> | undefined;
        const isDistinct = aggrArgs?.distinct === "DISTINCT" || aggrArgs?.distinct === true;

        let aggFunc: AggregateFunction;
        if (aggrName === "COUNT" && isDistinct) {
          aggFunc = "COUNT_DISTINCT";
        } else if (aggrName === "COUNT" || aggrName === "SUM" || aggrName === "AVG" || aggrName === "MIN" || aggrName === "MAX") {
          aggFunc = aggrName as AggregateFunction;
        } else {
          warnings.push(`Unsupported aggregate function: ${aggrName}`);
          continue;
        }

        // Get the column being aggregated
        const aggrExpr = aggrArgs?.expr as Record<string, unknown> | undefined;

        // Handle COUNT(*)
        if (
          aggrExpr?.type === "star" ||
          (aggrExpr?.type === "column_ref" && aggrExpr?.column === "*") ||
          (aggrExpr as Record<string, unknown>)?.value === "*"
        ) {
          // COUNT(*) - map to first table's first column (will warn)
          if (defaultTable) {
            aggregates.push({
              tableFullName: `${defaultTable.catalog}.${defaultTable.namespace}.${defaultTable.table}`,
              column: "*",
              function: aggFunc,
              alias,
            });
            warnings.push("COUNT(*) mapped to table level; select a specific column if needed");
          }
          continue;
        }

        if (aggrExpr?.type === "column_ref") {
          const resolved = resolveColumnRef(aggrExpr, aliasMap, defaultTable, warnings);
          if (resolved) {
            aggregates.push({
              tableFullName: resolved.tableFullName,
              column: resolved.column,
              function: aggFunc,
              alias,
            });
          }
        }
        continue;
      }

      // Check for function call (non-aggregate)
      if (expr.type === "function") {
        warnings.push(`Function "${String(expr.name ?? "")}" in SELECT is not supported and was ignored`);
        continue;
      }

      // Column reference
      if (expr.type === "column_ref") {
        // Check for star (table.*)
        if (
          expr.column === "*" ||
          (typeof expr.column === "object" && (expr.column as Record<string, unknown>)?.value === "*")
        ) {
          // table.* - skip, VB uses empty selectedColumns for all
          continue;
        }

        const resolved = resolveColumnRef(expr, aliasMap, defaultTable, warnings);
        if (resolved) {
          selectedColumns.push({
            tableFullName: resolved.tableFullName,
            column: resolved.column,
            alias,
          });
        }
        continue;
      }

      // Expression (arithmetic, etc.) - skip with warning
      if (expr.type === "binary_expr" || expr.type === "unary_expr" || expr.type === "case") {
        warnings.push("Computed expressions in SELECT are not supported and were ignored");
      }
    }
  }

  // ── Parse WHERE ──

  let filters: ParsedFilter[] = [];
  let filterLogic: FilterLogic = "AND";

  if (ast.where) {
    const whereResult = flattenWhere(
      ast.where as Record<string, unknown>,
      aliasMap,
      defaultTable,
      warnings
    );
    filters = whereResult.filters;
    filterLogic = whereResult.logic;
  }

  // ── Parse GROUP BY ──

  const groupByColumns: ParsedColumn[] = [];
  const groupByAst = ast.groupby as Record<string, unknown> | undefined;

  if (groupByAst && Array.isArray(groupByAst)) {
    // node-sql-parser v5 returns groupby as an array directly
    for (const entry of groupByAst) {
      const gbEntry = entry as Record<string, unknown>;
      if (gbEntry.type === "column_ref") {
        const resolved = resolveColumnRef(gbEntry, aliasMap, defaultTable, warnings);
        if (resolved) {
          groupByColumns.push({
            tableFullName: resolved.tableFullName,
            column: resolved.column,
          });
        }
      }
    }
  } else if (groupByAst && (groupByAst as Record<string, unknown>).columns) {
    // Some versions nest under .columns
    const gbCols = (groupByAst as Record<string, unknown>).columns as Record<string, unknown>[];
    for (const entry of gbCols) {
      if (entry.type === "column_ref") {
        const resolved = resolveColumnRef(entry, aliasMap, defaultTable, warnings);
        if (resolved) {
          groupByColumns.push({
            tableFullName: resolved.tableFullName,
            column: resolved.column,
          });
        }
      }
    }
  }

  // ── Parse ORDER BY ──

  const sorts: ParsedSort[] = [];
  const orderByAst = ast.orderby as Record<string, unknown>[] | undefined;

  if (orderByAst && Array.isArray(orderByAst)) {
    for (const entry of orderByAst) {
      const orderEntry = entry as Record<string, unknown>;
      const expr = orderEntry.expr as Record<string, unknown> | undefined;
      const direction = String(orderEntry.type ?? "ASC").toUpperCase() === "DESC" ? "DESC" : "ASC";

      if (expr?.type === "column_ref") {
        const resolved = resolveColumnRef(expr, aliasMap, defaultTable, warnings);
        if (resolved) {
          sorts.push({
            tableFullName: resolved.tableFullName,
            column: resolved.column,
            direction,
          });
        }
      } else {
        // ORDER BY alias or expression - try to match to aggregate alias
        warnings.push("ORDER BY expression or alias could not be mapped and was skipped");
      }
    }
  }

  return {
    tables,
    joins,
    selectedColumns,
    aggregates,
    groupByColumns,
    filters,
    filterLogic,
    sorts,
    warnings,
  };
}
