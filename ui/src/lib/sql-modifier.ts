/**
 * Pure functions for modifying SQL queries by manipulating clauses.
 * Used by the column header context menu in query results.
 *
 * All functions take a SQL string and return a modified SQL string,
 * or null if the modification is not possible.
 */

export type ColumnAction = "remove" | "groupBy" | "where" | "orderBy";

interface ClausePosition {
  /** Start index of the keyword (e.g., "SELECT", "WHERE") */
  start: number;
  /** End index of the keyword (after the keyword text) */
  keywordEnd: number;
}

interface ClausePositions {
  select: ClausePosition | null;
  from: ClausePosition | null;
  where: ClausePosition | null;
  groupBy: ClausePosition | null;
  orderBy: ClausePosition | null;
  having: ClausePosition | null;
  limit: ClausePosition | null;
}

/**
 * Scan a SQL string to locate top-level clause positions,
 * respecting string literals, comments, and parenthesis depth.
 */
export function findClausePositions(sql: string): ClausePositions {
  const positions: ClausePositions = {
    select: null,
    from: null,
    where: null,
    groupBy: null,
    orderBy: null,
    having: null,
    limit: null,
  };

  let inSQ = false;
  let inDQ = false;
  let inLC = false;
  let inBC = false;
  let depth = 0;

  function isWordBoundary(ch: string | undefined): boolean {
    return !ch || !/\w/.test(ch);
  }

  function matchKeyword(i: number, kw: string): boolean {
    if (i + kw.length > sql.length) return false;
    if (sql.slice(i, i + kw.length).toUpperCase() !== kw) return false;
    return isWordBoundary(sql[i - 1]) && isWordBoundary(sql[i + kw.length]);
  }

  for (let i = 0; i < sql.length; i++) {
    const ch = sql[i];
    const next = sql[i + 1];

    // String/comment state machine
    if (!inSQ && !inDQ && !inBC && !inLC) {
      if (ch === "-" && next === "-") { inLC = true; i++; continue; }
      if (ch === "/" && next === "*") { inBC = true; i++; continue; }
    }
    if (inLC) { if (ch === "\n") inLC = false; continue; }
    if (inBC) { if (ch === "*" && next === "/") { inBC = false; i++; } continue; }
    if ((inSQ || inDQ) && ch === "\\") { i++; continue; }
    if (!inDQ && ch === "'") {
      if (inSQ) { if (next === "'") { i++; continue; } inSQ = false; } else { inSQ = true; }
      continue;
    }
    if (!inSQ && ch === '"') {
      if (inDQ) { if (next === '"') { i++; continue; } inDQ = false; } else { inDQ = true; }
      continue;
    }

    if (ch === "(") { depth++; continue; }
    if (ch === ")") { depth--; continue; }

    // Only match keywords at depth 0
    if (depth !== 0 || inSQ || inDQ) continue;

    if (matchKeyword(i, "SELECT") && !positions.select) {
      positions.select = { start: i, keywordEnd: i + 6 };
      i += 5;
    } else if (matchKeyword(i, "FROM") && !positions.from) {
      positions.from = { start: i, keywordEnd: i + 4 };
      i += 3;
    } else if (matchKeyword(i, "WHERE") && !positions.where) {
      positions.where = { start: i, keywordEnd: i + 5 };
      i += 4;
    } else if (matchKeyword(i, "GROUP")) {
      const match = sql.slice(i).match(/^GROUP\s+BY/i);
      if (match && !positions.groupBy) {
        positions.groupBy = { start: i, keywordEnd: i + match[0].length };
        i += match[0].length - 1;
      }
    } else if (matchKeyword(i, "ORDER")) {
      const match = sql.slice(i).match(/^ORDER\s+BY/i);
      if (match && !positions.orderBy) {
        positions.orderBy = { start: i, keywordEnd: i + match[0].length };
        i += match[0].length - 1;
      }
    } else if (matchKeyword(i, "HAVING") && !positions.having) {
      positions.having = { start: i, keywordEnd: i + 6 };
      i += 5;
    } else if (matchKeyword(i, "LIMIT") && !positions.limit) {
      positions.limit = { start: i, keywordEnd: i + 5 };
      i += 4;
    }
  }

  return positions;
}

/**
 * Find the end boundary of a clause's content (where the next clause starts).
 */
function clauseContentEnd(positions: ClausePositions, clause: keyof ClausePositions, sqlLength: number): number {
  const order: (keyof ClausePositions)[] = ["select", "from", "where", "groupBy", "having", "orderBy", "limit"];
  const idx = order.indexOf(clause);

  for (let i = idx + 1; i < order.length; i++) {
    const next = positions[order[i]];
    if (next) return next.start;
  }

  return sqlLength;
}

/**
 * Extract the content of a clause (the text between the keyword and the next clause).
 */
function getClauseContent(sql: string, positions: ClausePositions, clause: keyof ClausePositions): string | null {
  const pos = positions[clause];
  if (!pos) return null;
  const end = clauseContentEnd(positions, clause, sql.length);
  return sql.slice(pos.keywordEnd, end).trim();
}

/**
 * Parse a comma-separated list of items, respecting parentheses and strings.
 * Returns trimmed items.
 */
function parseCommaList(text: string): string[] {
  const items: string[] = [];
  let current = "";
  let depth = 0;
  let inSQ = false;
  let inDQ = false;

  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    const next = text[i + 1];

    if ((inSQ || inDQ) && ch === "\\") { current += ch + (next || ""); i++; continue; }
    if (!inDQ && ch === "'") {
      if (inSQ && next === "'") { current += "''"; i++; continue; }
      inSQ = !inSQ;
      current += ch;
      continue;
    }
    if (!inSQ && ch === '"') {
      if (inDQ && next === '"') { current += '""'; i++; continue; }
      inDQ = !inDQ;
      current += ch;
      continue;
    }

    if (!inSQ && !inDQ) {
      if (ch === "(") { depth++; current += ch; continue; }
      if (ch === ")") { depth--; current += ch; continue; }
      if (ch === "," && depth === 0) {
        items.push(current.trim());
        current = "";
        continue;
      }
    }

    current += ch;
  }

  if (current.trim()) items.push(current.trim());
  return items;
}

/**
 * Check if a column name matches a target, handling aliases and table qualifiers.
 * Matches: "col", "t.col", "catalog.ns.table.col", "col AS alias"
 */
function columnMatches(item: string, columnName: string): boolean {
  const lower = item.toLowerCase();
  const target = columnName.toLowerCase();

  // Strip alias: "expression AS alias" or "expression alias"
  const asMatch = lower.match(/^(.+?)\s+as\s+\w+$/i);
  const base = asMatch ? asMatch[1].trim() : lower;

  // Exact match
  if (base === target) return true;

  // Table-qualified: ends with .columnName
  if (base.endsWith("." + target)) return true;

  // The item's alias matches the column name
  const aliasMatch = lower.match(/\s+as\s+(\w+)$/i);
  if (aliasMatch && aliasMatch[1] === target) return true;

  // No alias - check if the last word matches (for "expression column_name" style aliases)
  if (!asMatch) {
    const parts = lower.split(/\s+/);
    if (parts.length > 1 && parts[parts.length - 1] === target) return true;
  }

  return false;
}

/**
 * Remove a column from the SELECT list. Handles SELECT *.
 * Returns null if removing the last column (can't have empty SELECT).
 */
export function removeColumnFromSelect(
  sql: string,
  columnName: string,
  allColumns: string[],
): string | null {
  const positions = findClausePositions(sql);
  if (!positions.select) return null;

  const selectEnd = clauseContentEnd(positions, "select", sql.length);
  const selectContent = sql.slice(positions.select.keywordEnd, selectEnd).trim();

  // Handle DISTINCT prefix
  const distinctMatch = selectContent.match(/^DISTINCT\s+/i);
  const distinctPrefix = distinctMatch ? distinctMatch[0] : "";
  const listContent = distinctMatch ? selectContent.slice(distinctMatch[0].length) : selectContent;

  // Handle SELECT *
  if (listContent.trim() === "*") {
    const remaining = allColumns.filter((c) => !columnMatches(c, columnName));
    if (remaining.length === 0) return null;
    const newSelect = distinctPrefix + remaining.join(", ");
    return sql.slice(0, positions.select.keywordEnd) + " " + newSelect + " " + sql.slice(selectEnd).trimStart();
  }

  const items = parseCommaList(listContent);
  const filtered = items.filter((item) => !columnMatches(item, columnName));

  if (filtered.length === 0) return null;
  if (filtered.length === items.length) return sql; // Column not found, no change

  const newSelect = distinctPrefix + filtered.join(", ");
  return sql.slice(0, positions.select.keywordEnd) + " " + newSelect + " " + sql.slice(selectEnd).trimStart();
}

/**
 * Add a column to the GROUP BY clause. Creates the clause if it doesn't exist.
 * Skips if column is already present.
 */
export function addToGroupBy(sql: string, columnName: string): string {
  const positions = findClausePositions(sql);
  const content = getClauseContent(sql, positions, "groupBy");

  if (content !== null && positions.groupBy) {
    // Check if already present
    const items = parseCommaList(content);
    if (items.some((item) => columnMatches(item, columnName))) return sql;

    // Append to existing GROUP BY
    const end = clauseContentEnd(positions, "groupBy", sql.length);
    const existing = sql.slice(positions.groupBy.keywordEnd, end).trimEnd();
    return sql.slice(0, positions.groupBy.keywordEnd) + existing + ", " + columnName + " " + sql.slice(end).trimStart();
  }

  // Insert new GROUP BY clause
  const insertPoint = findInsertPoint(positions, "groupBy", sql.length);
  return sql.slice(0, insertPoint).trimEnd() + "\nGROUP BY " + columnName + "\n" + sql.slice(insertPoint).trimStart();
}

/**
 * Add a condition to the WHERE clause. Creates the clause if it doesn't exist.
 * Template varies by column type.
 */
export function addToWhere(sql: string, columnName: string, columnType: string): string {
  const condition = buildWhereCondition(columnName, columnType);
  const positions = findClausePositions(sql);

  if (positions.where) {
    // Append to existing WHERE
    const end = clauseContentEnd(positions, "where", sql.length);
    const existing = sql.slice(positions.where.keywordEnd, end).trimEnd();
    return sql.slice(0, positions.where.keywordEnd) + existing + " AND " + condition + " " + sql.slice(end).trimStart();
  }

  // Insert new WHERE clause
  const insertPoint = findInsertPoint(positions, "where", sql.length);
  return sql.slice(0, insertPoint).trimEnd() + "\nWHERE " + condition + "\n" + sql.slice(insertPoint).trimStart();
}

/**
 * Add a column to the ORDER BY clause. Creates the clause if it doesn't exist.
 * Skips if column is already present.
 */
export function addToOrderBy(sql: string, columnName: string): string {
  const positions = findClausePositions(sql);
  const content = getClauseContent(sql, positions, "orderBy");

  if (content !== null && positions.orderBy) {
    // Check if already present (with or without ASC/DESC)
    const items = parseCommaList(content);
    const isDuplicate = items.some((item) => {
      const stripped = item.replace(/\s+(ASC|DESC)\s*$/i, "").trim();
      return columnMatches(stripped, columnName);
    });
    if (isDuplicate) return sql;

    // Append to existing ORDER BY
    const end = clauseContentEnd(positions, "orderBy", sql.length);
    const existing = sql.slice(positions.orderBy.keywordEnd, end).trimEnd();
    return sql.slice(0, positions.orderBy.keywordEnd) + existing + ", " + columnName + " " + sql.slice(end).trimStart();
  }

  // Insert new ORDER BY clause
  const insertPoint = findInsertPoint(positions, "orderBy", sql.length);
  return sql.slice(0, insertPoint).trimEnd() + "\nORDER BY " + columnName + "\n" + sql.slice(insertPoint).trimStart();
}

/**
 * Find the right insertion point for a new clause, maintaining SQL clause order.
 */
function findInsertPoint(positions: ClausePositions, clause: keyof ClausePositions, sqlLength: number): number {
  // Insert before these clauses (first one found) to maintain SQL clause order
  const beforeClauses: Record<string, (keyof ClausePositions)[]> = {
    where: ["groupBy", "having", "orderBy", "limit"],
    groupBy: ["having", "orderBy", "limit"],
    having: ["orderBy", "limit"],
    orderBy: ["limit"],
    limit: [],
  };

  // Find the first "after" clause that has content - insert after its content ends
  const before = beforeClauses[clause];
  if (before) {
    for (const bc of before) {
      if (positions[bc]) {
        return positions[bc]!.start;
      }
    }
  }

  // No clause to insert before - insert at the end of the SQL
  return sqlLength;
}

export interface TableRef {
  /** Full dotted table path (e.g., "baseball.mlb.batting") */
  path: string;
  /** Alias if present, otherwise null */
  alias: string | null;
  /** The reference to use in SQL: alias if present, otherwise the full path */
  ref: string;
}

/** SQL keywords that should not be treated as implicit table aliases. */
const TABLE_ALIAS_KEYWORDS = new Set([
  "join", "inner", "left", "right", "full", "cross", "outer", "natural",
  "where", "group", "order", "having", "limit", "offset", "union",
  "intersect", "except", "on", "using", "set", "into",
]);

/**
 * Parse a single table reference: `dotted.name [AS] alias`
 * Returns null if the text doesn't start with an identifier.
 */
function parseOneTableRef(text: string): TableRef | null {
  const match = text.match(/^([\w.]+)(?:\s+AS\s+(\w+)|\s+(\w+))?/i);
  if (!match) return null;

  const path = match[1];
  const explicitAlias = match[2] ?? null;
  const implicitAlias = match[3] ?? null;

  let alias: string | null = null;
  if (explicitAlias) {
    alias = explicitAlias;
  } else if (implicitAlias && !TABLE_ALIAS_KEYWORDS.has(implicitAlias.toLowerCase())) {
    alias = implicitAlias;
  }

  return { path, alias, ref: alias ?? path };
}

/**
 * Extract the first table reference from the FROM clause.
 * Returns the alias if present, otherwise the full table path.
 * Returns null if no FROM clause is found.
 */
export function extractTableRef(sql: string): string | null {
  const refs = extractAllTableRefs(sql);
  return refs.length > 0 ? refs[0].ref : null;
}

/**
 * Extract ALL table references from the FROM clause, including JOINed tables.
 * Handles: `FROM t1 JOIN t2 ON ...`, `FROM t1 LEFT JOIN t2 AS b ON ...`, etc.
 * Returns an array of TableRef objects.
 */
export function extractAllTableRefs(sql: string): TableRef[] {
  const positions = findClausePositions(sql);
  if (!positions.from) return [];

  const end = clauseContentEnd(positions, "from", sql.length);
  const fromContent = sql.slice(positions.from.keywordEnd, end).trim();
  const refs: TableRef[] = [];

  // Parse the first table
  const first = parseOneTableRef(fromContent);
  if (!first) return [];
  refs.push(first);

  // Find all JOIN clauses and extract their table references
  // Pattern: [LEFT|RIGHT|INNER|FULL|CROSS] [OUTER] JOIN <table_ref>
  const joinRegex = /\b(?:(?:LEFT|RIGHT|INNER|FULL|CROSS)\s+(?:OUTER\s+)?)?JOIN\s+/gi;
  let joinMatch: RegExpExecArray | null;

  while ((joinMatch = joinRegex.exec(fromContent)) !== null) {
    const afterJoin = fromContent.slice(joinMatch.index + joinMatch[0].length);
    const ref = parseOneTableRef(afterJoin.trim());
    if (ref) {
      refs.push(ref);
    }
  }

  return refs;
}

/**
 * Build a column-to-table-ref mapping using table schemas.
 * For each column name, finds the table it belongs to.
 * If a column exists in multiple tables (ambiguous), it is left unmapped.
 */
export function buildColumnTableMap(
  tableRefs: TableRef[],
  tableSchemas: ReadonlyMap<string, ReadonlyArray<{ name: string }>>,
): Map<string, string> {
  const columnToRef = new Map<string, string>();
  const ambiguous = new Set<string>();

  for (const tref of tableRefs) {
    const schema = tableSchemas.get(tref.path);
    if (!schema) continue;

    for (const col of schema) {
      const colLower = col.name.toLowerCase();
      if (ambiguous.has(colLower)) continue;

      if (columnToRef.has(colLower)) {
        // Column exists in multiple tables - mark as ambiguous
        ambiguous.add(colLower);
        columnToRef.delete(colLower);
      } else {
        columnToRef.set(colLower, tref.ref);
      }
    }
  }

  return columnToRef;
}

/**
 * Add a WHERE condition with a specific value (e.g., from clicking a top value in column stats).
 * Type-aware: strings get quotes, numbers/booleans don't, nulls use IS NULL.
 */
export function addToWhereWithValue(
  sql: string,
  columnName: string,
  value: string,
  columnType: string,
): string {
  const condition = buildWhereValueCondition(columnName, value, columnType);
  const positions = findClausePositions(sql);

  if (positions.where) {
    const end = clauseContentEnd(positions, "where", sql.length);
    const existing = sql.slice(positions.where.keywordEnd, end).trimEnd();
    return sql.slice(0, positions.where.keywordEnd) + existing + " AND " + condition + " " + sql.slice(end).trimStart();
  }

  const insertPoint = findInsertPoint(positions, "where", sql.length);
  return sql.slice(0, insertPoint).trimEnd() + "\nWHERE " + condition + "\n" + sql.slice(insertPoint).trimStart();
}

/**
 * Build a WHERE condition with a concrete value, respecting column type.
 */
function buildWhereValueCondition(columnName: string, value: string, columnType: string): string {
  // Handle null values (case-insensitive)
  const valueLower = value.toLowerCase().trim();
  if (valueLower === "null" || valueLower === "none" || value === "") {
    return `${columnName} IS NULL`;
  }

  const t = columnType.toLowerCase();

  // Boolean
  if (t.includes("bool")) {
    const boolVal = value.toLowerCase() === "true" || value === "1" ? "true" : "false";
    return `${columnName} = ${boolVal}`;
  }

  // Numeric types - don't quote if value is actually numeric
  if (
    t.includes("int") || t.includes("long") || t.includes("float") ||
    t.includes("double") || t.includes("decimal") || t.includes("number") ||
    t.includes("numeric") || t.includes("bigint") || t.includes("smallint") ||
    t.includes("tinyint") || t.includes("real") || t.includes("hugeint")
  ) {
    // Only leave unquoted if the value matches a numeric literal (including scientific notation).
    // Non-numeric values safely fall through to the string-escaping branch below.
    if (/^-?\d+(\.\d+)?([eE][+-]?\d+)?$/.test(value)) {
      return `${columnName} = ${value}`;
    }
  }

  // Default: string-like - single-quote the value, escaping internal quotes
  const escaped = value.replace(/'/g, "''");
  return `${columnName} = '${escaped}'`;
}

/**
 * Build a WHERE condition template based on column type.
 */
function buildWhereCondition(columnName: string, columnType: string): string {
  const t = columnType.toLowerCase();

  if (t.includes("bool")) {
    return `${columnName} = true`;
  }
  if (t.includes("int") || t.includes("long") || t.includes("float") || t.includes("double") || t.includes("decimal") || t.includes("number") || t.includes("numeric")) {
    return `${columnName} = 0`;
  }
  if (t.includes("date") || t.includes("timestamp")) {
    const year = new Date().getFullYear();
    return `${columnName} >= '${year}-01-01'`;
  }
  // Default: string-like
  return `${columnName} = ''`;
}
