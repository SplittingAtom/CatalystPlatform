import { describe, expect, it } from "vitest";
import { openedOf, queryContextFor, queryResultOf, sendToChatText, toolInputSql } from "../src/query/model";

describe("query model", () => {
  it("lifts total_count and execution time, and caps the grid at 200 rows", () => {
    const data = { a: Array.from({ length: 500 }, (_, i) => i) };
    const r = queryResultOf({ schema: [{ name: "a", type: "int" }], data, row_count: 500, total_count: 9000, execution_time_ms: 3.2 });
    expect(r.row_count).toBe(200);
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
    expect(ready.structuredContent).toEqual({ sql: "SELECT 1", status: "ready", columns: [{ name: "a", type: "int" }], row_count: 1, total: 7 });
    expect(ready.text).toContain("1 of 7 rows");
    expect(queryContextFor({ state: "error", sql: "x", error: "boom" }, "x").text).toContain("boom");
  });

  it("fences the SQL for the chat", () => {
    expect(sendToChatText("  SELECT 1 \n")).toBe("```sql\nSELECT 1\n```");
  });
});
