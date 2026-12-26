import { describe, expect, it } from "vitest";
import { LAKE_QUERY_MAX_ROWS, formatMs, rowCountText, openedOf, queryContextFor, queryResultOf, sendToChatText, toolInputSql } from "../src/query/model";

describe("query model", () => {
  it("lifts total_count and execution time, and keeps up to 1000 rows (sort/filter/chart work on these)", () => {
    expect(LAKE_QUERY_MAX_ROWS).toBe(1000);
    const data = { a: Array.from({ length: 1500 }, (_, i) => i) };
    const r = queryResultOf({ schema: [{ name: "a", type: "int" }], data, row_count: 1500, total_count: 9000, execution_time_ms: 3.2 });
    expect(r.row_count).toBe(1000);
    expect(r.total).toBe(9000);
    expect(r.elapsedMs).toBe(3.2);
  });

  it("falls back to row_count as the total and tolerates garbage", () => {
    expect(queryResultOf({ schema: [{ name: "a", type: "int" }], data: { a: [1] }, row_count: 1 }).total).toBe(1);
    expect(queryResultOf(null)).toEqual({ schema: [], data: {}, row_count: 0 });
    expect(queryResultOf({ row_count: "x", total_count: -5 })).toEqual({ schema: [], data: {}, row_count: 0, total: 0 });
  });

  it("reads open_lake_query results and tool-input re-fills", () => {
    expect(openedOf({})).toBeNull();
    expect(openedOf({ sql: "SELECT 1" })).toEqual({ sql: "SELECT 1" });
    expect(openedOf({ sql: "SELECT 1", result: { schema: [], data: {}, row_count: 0 } })?.result?.row_count).toBe(0);
    expect(openedOf({ sql: "DROP x", error: "Only SELECT queries are allowed" })).toEqual({ sql: "DROP x", error: "Only SELECT queries are allowed" });
    expect(toolInputSql({ sql: "SELECT 2" })).toBe("SELECT 2");
    expect(toolInputSql({ sql: 2 })).toBeNull();
    expect(toolInputSql(undefined)).toBeNull();
  });

  it("publishes the editor SQL in every context state", () => {
    expect(queryContextFor({ state: "idle" }, "SELECT 1").text).toContain("not run yet");
    expect(queryContextFor({ state: "idle" }, "").text).toBe("Lake Query editor is empty.");
    const ready = queryContextFor({ state: "ready", sql: "SELECT 1", result: { schema: [{ name: "a", type: "int" }], data: { a: [1] }, row_count: 1, total: 7 } }, "SELECT 1");
    expect(ready.structuredContent).toEqual({ sql: "SELECT 1", engine: "duckdb", status: "ready", columns: [{ name: "a", type: "int" }], row_count: 1, total: 7 });
    expect(ready.text).toContain("1 of 7 rows");
    expect(queryContextFor({ state: "error", sql: "x", error: "boom" }, "x").text).toContain("boom");
  });

  it("fences the SQL for the chat", () => {
    expect(sendToChatText("  SELECT 1 \n")).toBe("```sql\nSELECT 1\n```");
  });
});

describe("engines", () => {
  it("maps any value to an engine and the engine to its tool", async () => {
    const { engineOf, engineTool } = await import("../src/query/model");
    expect(engineOf("DataFusion")).toBe("datafusion");
    expect(engineOf("spark")).toBe("duckdb");
    expect(engineOf(undefined)).toBe("duckdb");
    expect(engineTool("datafusion")).toBe("query_sql_datafusion");
    expect(engineTool("duckdb")).toBe("query_sql_readonly");
  });

  it("carries the host's engine on open and tool-input, and leaves it unset when absent", async () => {
    const { toolInputOpened } = await import("../src/query/model");
    expect(openedOf({ sql: "SELECT 1", engine: "datafusion" })?.engine).toBe("datafusion");
    expect(openedOf({ sql: "SELECT 1" })?.engine).toBeUndefined();
    expect(toolInputOpened({ sql: "SELECT 2", engine: "datafusion" })).toEqual({ sql: "SELECT 2", engine: "datafusion" });
    expect(toolInputOpened({ sql: "SELECT 2" })).toEqual({ sql: "SELECT 2" });
    expect(toolInputOpened({})).toBeNull();
  });

  it("reads truncated and puts the engine in the model context", () => {
    expect(queryResultOf({ schema: [], data: {}, row_count: 0, truncated: true }).truncated).toBe(true);
    expect(queryResultOf({ schema: [], data: {}, row_count: 0 }).truncated).toBeUndefined();
    const ctx = queryContextFor({ state: "idle" }, "SELECT 1", "datafusion");
    expect(ctx.structuredContent.engine).toBe("datafusion");
    expect(ctx.text).toContain("on DataFusion");
    expect(queryContextFor({ state: "idle" }, "SELECT 1").structuredContent.engine).toBe("duckdb");
  });

  it("formats durations as ms under a second and seconds above", () => {
    expect(formatMs(12.4)).toBe("12 ms");
    expect(formatMs(999.4)).toBe("999 ms");
    expect(formatMs(1234)).toBe("1.23 s");
    expect(formatMs(65000)).toBe("65.0 s");
  });

  it("words the row count: loaded, capped and filtered", () => {
    expect(rowCountText(1, 1)).toBe("1 row");
    expect(rowCountText(2, 2, 2)).toBe("2 rows");
    expect(rowCountText(2, 2, 50)).toBe("first 2 of 50 rows");
    expect(rowCountText(1, 2, 50)).toBe("1 shown · first 2 of 50 rows");
    expect(rowCountText(1000, 1000, 59986052)).toBe("first 1,000 of 59,986,052 rows");
  });
});
