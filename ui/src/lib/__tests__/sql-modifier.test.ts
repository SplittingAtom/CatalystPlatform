import { describe, it, expect } from "vitest";
import {
  findClausePositions,
  removeColumnFromSelect,
  addToGroupBy,
  addToWhere,
  addToOrderBy,
  extractTableRef,
  extractAllTableRefs,
  buildColumnTableMap,
} from "../sql-modifier";

// ---------------------------------------------------------------------------
// findClausePositions
// ---------------------------------------------------------------------------
describe("findClausePositions", () => {
  it("finds all clauses in a full query", () => {
    const sql = "SELECT a FROM t WHERE x = 1 GROUP BY a ORDER BY a LIMIT 10";
    const pos = findClausePositions(sql);
    expect(pos.select).not.toBeNull();
    expect(pos.from).not.toBeNull();
    expect(pos.where).not.toBeNull();
    expect(pos.groupBy).not.toBeNull();
    expect(pos.orderBy).not.toBeNull();
    expect(pos.limit).not.toBeNull();
  });

  it("ignores keywords inside string literals", () => {
    const sql = "SELECT 'WHERE x' FROM t";
    const pos = findClausePositions(sql);
    expect(pos.where).toBeNull();
  });

  it("ignores keywords inside block comments", () => {
    const sql = "SELECT a /* WHERE x */ FROM t";
    const pos = findClausePositions(sql);
    expect(pos.where).toBeNull();
    expect(pos.from).not.toBeNull();
  });

  it("ignores keywords inside line comments", () => {
    const sql = "SELECT a -- WHERE x\nFROM t";
    const pos = findClausePositions(sql);
    expect(pos.where).toBeNull();
    expect(pos.from).not.toBeNull();
  });

  it("ignores keywords inside subqueries (parenthesized)", () => {
    const sql = "SELECT (SELECT 1 FROM dual) FROM t";
    const pos = findClausePositions(sql);
    // Only the outer FROM should be detected
    expect(pos.from!.start).toBeGreaterThan(20);
  });
});

// ---------------------------------------------------------------------------
// removeColumnFromSelect
// ---------------------------------------------------------------------------
describe("removeColumnFromSelect", () => {
  it("removes a column from a multi-column SELECT", () => {
    const sql = "SELECT a, b, c FROM t";
    const result = removeColumnFromSelect(sql, "b", ["a", "b", "c"]);
    expect(result).toBe("SELECT a, c FROM t");
  });

  it("returns null when removing the last column", () => {
    const sql = "SELECT a FROM t";
    const result = removeColumnFromSelect(sql, "a", ["a"]);
    expect(result).toBeNull();
  });

  it("expands SELECT * and removes the specified column", () => {
    const sql = "SELECT * FROM t";
    const result = removeColumnFromSelect(sql, "b", ["a", "b", "c"]);
    expect(result).toBe("SELECT a, c FROM t");
  });

  it("returns null when removing from SELECT * with only one column", () => {
    const sql = "SELECT * FROM t";
    const result = removeColumnFromSelect(sql, "a", ["a"]);
    expect(result).toBeNull();
  });

  it("handles table-qualified columns", () => {
    const sql = "SELECT t.a, t.b, t.c FROM t";
    const result = removeColumnFromSelect(sql, "b", ["a", "b", "c"]);
    expect(result).toBe("SELECT t.a, t.c FROM t");
  });

  it("handles aliased columns", () => {
    const sql = "SELECT a, b AS beta, c FROM t";
    const result = removeColumnFromSelect(sql, "beta", ["a", "b", "c"]);
    expect(result).toBe("SELECT a, c FROM t");
  });

  it("handles SELECT DISTINCT", () => {
    const sql = "SELECT DISTINCT a, b, c FROM t";
    const result = removeColumnFromSelect(sql, "b", ["a", "b", "c"]);
    expect(result).toBe("SELECT DISTINCT a, c FROM t");
  });

  it("returns the sql unchanged if column not found", () => {
    const sql = "SELECT a, b FROM t";
    const result = removeColumnFromSelect(sql, "z", ["a", "b"]);
    expect(result).toBe(sql);
  });

  it("handles multiline queries", () => {
    const sql = "SELECT\n  a,\n  b,\n  c\nFROM t";
    const result = removeColumnFromSelect(sql, "b", ["a", "b", "c"]);
    expect(result).toBe("SELECT a, c FROM t");
  });
});

// ---------------------------------------------------------------------------
// addToGroupBy
// ---------------------------------------------------------------------------
describe("addToGroupBy", () => {
  it("appends to existing GROUP BY", () => {
    const sql = "SELECT a, b FROM t GROUP BY a";
    const result = addToGroupBy(sql, "b");
    expect(result).toContain("GROUP BY a, b");
  });

  it("creates GROUP BY when none exists", () => {
    const sql = "SELECT a, b FROM t";
    const result = addToGroupBy(sql, "a");
    expect(result).toContain("GROUP BY a");
  });

  it("skips duplicate column", () => {
    const sql = "SELECT a FROM t GROUP BY a";
    const result = addToGroupBy(sql, "a");
    expect(result).toBe(sql);
  });

  it("inserts before ORDER BY", () => {
    const sql = "SELECT a FROM t ORDER BY a";
    const result = addToGroupBy(sql, "a");
    expect(result.indexOf("GROUP BY")).toBeLessThan(result.indexOf("ORDER BY"));
  });

  it("inserts before LIMIT", () => {
    const sql = "SELECT a FROM t LIMIT 10";
    const result = addToGroupBy(sql, "a");
    expect(result.indexOf("GROUP BY")).toBeLessThan(result.indexOf("LIMIT"));
  });

  it("handles table-qualified column deduplication", () => {
    const sql = "SELECT t.a FROM t GROUP BY t.a";
    const result = addToGroupBy(sql, "a");
    // t.a matches a, so should skip
    expect(result).toBe(sql);
  });
});

// ---------------------------------------------------------------------------
// addToWhere
// ---------------------------------------------------------------------------
describe("addToWhere", () => {
  it("appends AND to existing WHERE", () => {
    const sql = "SELECT a FROM t WHERE x = 1";
    const result = addToWhere(sql, "y", "string");
    expect(result).toContain("WHERE x = 1 AND y = ''");
  });

  it("creates WHERE when none exists", () => {
    const sql = "SELECT a FROM t";
    const result = addToWhere(sql, "x", "string");
    expect(result).toContain("WHERE x = ''");
  });

  it("uses number template for int type", () => {
    const sql = "SELECT a FROM t";
    const result = addToWhere(sql, "x", "integer");
    expect(result).toContain("x = 0");
  });

  it("uses number template for long type", () => {
    const sql = "SELECT a FROM t";
    const result = addToWhere(sql, "x", "long");
    expect(result).toContain("x = 0");
  });

  it("uses number template for double type", () => {
    const sql = "SELECT a FROM t";
    const result = addToWhere(sql, "x", "double");
    expect(result).toContain("x = 0");
  });

  it("uses boolean template for boolean type", () => {
    const sql = "SELECT a FROM t";
    const result = addToWhere(sql, "x", "boolean");
    expect(result).toContain("x = true");
  });

  it("uses date template for timestamp type", () => {
    const sql = "SELECT a FROM t";
    const result = addToWhere(sql, "x", "timestamp");
    expect(result).toContain(`x >= '${new Date().getFullYear()}-01-01'`);
  });

  it("uses date template for date type", () => {
    const sql = "SELECT a FROM t";
    const result = addToWhere(sql, "x", "date");
    expect(result).toContain(`x >= '${new Date().getFullYear()}-01-01'`);
  });

  it("inserts before GROUP BY", () => {
    const sql = "SELECT a FROM t GROUP BY a";
    const result = addToWhere(sql, "x", "string");
    expect(result.indexOf("WHERE")).toBeLessThan(result.indexOf("GROUP BY"));
  });

  it("inserts before ORDER BY when no GROUP BY", () => {
    const sql = "SELECT a FROM t ORDER BY a";
    const result = addToWhere(sql, "x", "string");
    expect(result.indexOf("WHERE")).toBeLessThan(result.indexOf("ORDER BY"));
  });
});

// ---------------------------------------------------------------------------
// addToOrderBy
// ---------------------------------------------------------------------------
describe("addToOrderBy", () => {
  it("appends to existing ORDER BY", () => {
    const sql = "SELECT a, b FROM t ORDER BY a";
    const result = addToOrderBy(sql, "b");
    expect(result).toContain("ORDER BY a, b");
  });

  it("creates ORDER BY when none exists", () => {
    const sql = "SELECT a, b FROM t";
    const result = addToOrderBy(sql, "a");
    expect(result).toContain("ORDER BY a");
  });

  it("skips duplicate column", () => {
    const sql = "SELECT a FROM t ORDER BY a";
    const result = addToOrderBy(sql, "a");
    expect(result).toBe(sql);
  });

  it("skips duplicate column with ASC/DESC suffix", () => {
    const sql = "SELECT a FROM t ORDER BY a ASC";
    const result = addToOrderBy(sql, "a");
    expect(result).toBe(sql);
  });

  it("inserts before LIMIT", () => {
    const sql = "SELECT a FROM t LIMIT 10";
    const result = addToOrderBy(sql, "a");
    expect(result.indexOf("ORDER BY")).toBeLessThan(result.indexOf("LIMIT"));
  });

  it("handles table-qualified column deduplication", () => {
    const sql = "SELECT t.a FROM t ORDER BY t.a";
    const result = addToOrderBy(sql, "a");
    expect(result).toBe(sql);
  });
});

// ---------------------------------------------------------------------------
// Edge cases: complex queries
// ---------------------------------------------------------------------------
describe("complex queries", () => {
  it("handles full query with all clauses", () => {
    const sql = "SELECT a, b, c FROM t WHERE x = 1 GROUP BY a ORDER BY b LIMIT 100";
    const result = addToGroupBy(sql, "c");
    expect(result).toContain("GROUP BY a, c");
    expect(result).toContain("ORDER BY b");
    expect(result).toContain("LIMIT 100");
  });

  it("handles multiline query with WHERE addition", () => {
    const sql = `SELECT a, b
FROM t
ORDER BY a
LIMIT 10`;
    const result = addToWhere(sql, "a", "string");
    expect(result).toContain("WHERE a = ''");
    expect(result.indexOf("WHERE")).toBeLessThan(result.indexOf("ORDER BY"));
  });

  it("handles three-part table names in FROM", () => {
    const sql = "SELECT * FROM baseball.mlb.batting";
    const result = addToOrderBy(sql, "player_id");
    expect(result).toContain("ORDER BY player_id");
    expect(result).toContain("FROM baseball.mlb.batting");
  });

  it("preserves LIMIT when adding ORDER BY", () => {
    const sql = "SELECT * FROM t LIMIT 1000";
    const result = addToOrderBy(sql, "id");
    expect(result).toContain("ORDER BY id");
    expect(result).toContain("LIMIT 1000");
    expect(result.indexOf("ORDER BY")).toBeLessThan(result.indexOf("LIMIT"));
  });
});

// ---------------------------------------------------------------------------
// extractTableRef (backward compat - returns first table only)
// ---------------------------------------------------------------------------
describe("extractTableRef", () => {
  it("extracts a simple table name", () => {
    expect(extractTableRef("SELECT a FROM t")).toBe("t");
  });

  it("extracts a three-part table name", () => {
    expect(extractTableRef("SELECT * FROM baseball.mlb.batting")).toBe("baseball.mlb.batting");
  });

  it("returns alias when AS keyword is used", () => {
    expect(extractTableRef("SELECT * FROM baseball.mlb.batting AS b")).toBe("b");
  });

  it("returns alias when implicit alias is used", () => {
    expect(extractTableRef("SELECT * FROM baseball.mlb.batting b")).toBe("b");
  });

  it("returns null when no FROM clause", () => {
    expect(extractTableRef("SELECT 1")).toBeNull();
  });

  it("returns first table ref when JOINs present", () => {
    expect(extractTableRef("SELECT * FROM t1 JOIN t2 ON t1.id = t2.id")).toBe("t1");
  });

  it("extracts table ref from multiline query", () => {
    const sql = `SELECT a, b
FROM baseball.mlb.batting
WHERE a > 0`;
    expect(extractTableRef(sql)).toBe("baseball.mlb.batting");
  });
});

// ---------------------------------------------------------------------------
// extractAllTableRefs
// ---------------------------------------------------------------------------
describe("extractAllTableRefs", () => {
  it("returns single table", () => {
    const refs = extractAllTableRefs("SELECT * FROM baseball.mlb.batting");
    expect(refs).toHaveLength(1);
    expect(refs[0]).toEqual({ path: "baseball.mlb.batting", alias: null, ref: "baseball.mlb.batting" });
  });

  it("returns both tables from a simple JOIN", () => {
    const refs = extractAllTableRefs("SELECT * FROM t1 JOIN t2 ON t1.id = t2.id");
    expect(refs).toHaveLength(2);
    expect(refs[0].ref).toBe("t1");
    expect(refs[1].ref).toBe("t2");
  });

  it("returns tables from LEFT JOIN with aliases", () => {
    const refs = extractAllTableRefs(
      "SELECT * FROM baseball.mlb.batting b LEFT JOIN baseball.mlb.teams t ON b.team_id = t.team_id"
    );
    expect(refs).toHaveLength(2);
    expect(refs[0]).toEqual({ path: "baseball.mlb.batting", alias: "b", ref: "b" });
    expect(refs[1]).toEqual({ path: "baseball.mlb.teams", alias: "t", ref: "t" });
  });

  it("handles INNER JOIN, RIGHT JOIN, FULL OUTER JOIN", () => {
    const refs = extractAllTableRefs(
      "SELECT * FROM t1 INNER JOIN t2 ON t1.a = t2.a RIGHT JOIN t3 ON t2.b = t3.b FULL OUTER JOIN t4 ON t3.c = t4.c"
    );
    expect(refs).toHaveLength(4);
    expect(refs.map((r) => r.ref)).toEqual(["t1", "t2", "t3", "t4"]);
  });

  it("handles AS aliases on JOINed tables", () => {
    const refs = extractAllTableRefs(
      "SELECT * FROM t1 AS a JOIN t2 AS b ON a.id = b.id"
    );
    expect(refs).toHaveLength(2);
    expect(refs[0]).toEqual({ path: "t1", alias: "a", ref: "a" });
    expect(refs[1]).toEqual({ path: "t2", alias: "b", ref: "b" });
  });

  it("returns empty array when no FROM clause", () => {
    expect(extractAllTableRefs("SELECT 1")).toEqual([]);
  });

  it("handles multiline JOIN query", () => {
    const sql = `SELECT *
FROM baseball.mlb.batting b
LEFT JOIN baseball.mlb.teams t
  ON b.team_id = t.team_id
WHERE b.year > 2020`;
    const refs = extractAllTableRefs(sql);
    expect(refs).toHaveLength(2);
    expect(refs[0].ref).toBe("b");
    expect(refs[1].ref).toBe("t");
  });
});

// ---------------------------------------------------------------------------
// buildColumnTableMap
// ---------------------------------------------------------------------------
describe("buildColumnTableMap", () => {
  it("maps columns to their source table ref", () => {
    const tableRefs = [
      { path: "baseball.mlb.batting", alias: "b", ref: "b" },
      { path: "baseball.mlb.teams", alias: "t", ref: "t" },
    ];
    const schemas = new Map([
      ["baseball.mlb.batting", [{ name: "player_id" }, { name: "team_id" }, { name: "hits" }]],
      ["baseball.mlb.teams", [{ name: "team_id" }, { name: "team_name" }, { name: "city" }]],
    ]);
    const map = buildColumnTableMap(tableRefs, schemas);

    expect(map.get("player_id")).toBe("b");
    expect(map.get("hits")).toBe("b");
    expect(map.get("team_name")).toBe("t");
    expect(map.get("city")).toBe("t");
    // team_id is ambiguous (exists in both) - should not be in map
    expect(map.has("team_id")).toBe(false);
  });

  it("returns empty map when no schemas available", () => {
    const tableRefs = [{ path: "t1", alias: null, ref: "t1" }];
    const schemas = new Map<string, Array<{ name: string }>>();
    const map = buildColumnTableMap(tableRefs, schemas);
    expect(map.size).toBe(0);
  });

  it("handles single table (all columns map to it)", () => {
    const tableRefs = [{ path: "baseball.mlb.batting", alias: null, ref: "baseball.mlb.batting" }];
    const schemas = new Map([
      ["baseball.mlb.batting", [{ name: "player_id" }, { name: "hits" }]],
    ]);
    const map = buildColumnTableMap(tableRefs, schemas);
    expect(map.get("player_id")).toBe("baseball.mlb.batting");
    expect(map.get("hits")).toBe("baseball.mlb.batting");
  });
});

// ---------------------------------------------------------------------------
// Qualified column names (tablename.fieldname format)
// ---------------------------------------------------------------------------
describe("qualified column names", () => {
  it("adds qualified column to GROUP BY", () => {
    const sql = "SELECT * FROM baseball.mlb.batting";
    const result = addToGroupBy(sql, "baseball.mlb.batting.team_id");
    expect(result).toContain("GROUP BY baseball.mlb.batting.team_id");
  });

  it("adds qualified column to WHERE", () => {
    const sql = "SELECT * FROM baseball.mlb.batting";
    const result = addToWhere(sql, "baseball.mlb.batting.year", "integer");
    expect(result).toContain("baseball.mlb.batting.year = 0");
  });

  it("adds qualified column to ORDER BY", () => {
    const sql = "SELECT * FROM baseball.mlb.batting";
    const result = addToOrderBy(sql, "baseball.mlb.batting.player_id");
    expect(result).toContain("ORDER BY baseball.mlb.batting.player_id");
  });

  it("expands SELECT * with qualified column names on remove", () => {
    const sql = "SELECT * FROM baseball.mlb.batting";
    const result = removeColumnFromSelect(
      sql,
      "b",
      ["baseball.mlb.batting.a", "baseball.mlb.batting.b", "baseball.mlb.batting.c"],
    );
    expect(result).toContain("baseball.mlb.batting.a, baseball.mlb.batting.c");
    expect(result).not.toContain("baseball.mlb.batting.b");
  });

  it("detects duplicate qualified column in GROUP BY", () => {
    const sql = "SELECT * FROM t GROUP BY t.a";
    const result = addToGroupBy(sql, "t.a");
    expect(result).toBe(sql);
  });

  it("detects duplicate qualified column in ORDER BY with ASC", () => {
    const sql = "SELECT * FROM t ORDER BY t.a ASC";
    const result = addToOrderBy(sql, "t.a");
    expect(result).toBe(sql);
  });

  it("uses aliased table ref for qualified names", () => {
    const sql = "SELECT * FROM baseball.mlb.batting b";
    const ref = extractTableRef(sql);
    expect(ref).toBe("b");
    const result = addToOrderBy(sql, `${ref}.player_id`);
    expect(result).toContain("ORDER BY b.player_id");
  });
});
