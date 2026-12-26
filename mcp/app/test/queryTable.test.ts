import { describe, expect, it } from "vitest";
import { compareCells, nextSort, parseFilter, toNumber, viewRows } from "../src/query/table";
import type { Preview } from "../src/model";

const result: Preview = {
  schema: [{ name: "team", type: "string" }, { name: "hr", type: "long" }, { name: "avg", type: "double" }],
  data: { team: ["NYA", "BOS", "nya", null, "LAN"], hr: [30, null, 12, 45, 30], avg: [0.3, 0.25, "0.31", 0.2, 0.28] },
  row_count: 5,
};

describe("table sort", () => {
  it("cycles a column asc -> desc -> off and restarts on a new column", () => {
    expect(nextSort(null, "hr")).toEqual({ column: "hr", dir: "asc" });
    expect(nextSort({ column: "hr", dir: "asc" }, "hr")).toEqual({ column: "hr", dir: "desc" });
    expect(nextSort({ column: "hr", dir: "desc" }, "hr")).toBeNull();
    expect(nextSort({ column: "hr", dir: "desc" }, "team")).toEqual({ column: "team", dir: "asc" });
  });

  it("compares numbers numerically, strings naturally and puts nulls last", () => {
    expect(compareCells(2, 10)).toBeLessThan(0);
    expect(compareCells("item2", "item10")).toBeLessThan(0);
    expect(compareCells(null, 1)).toBeGreaterThan(0);
    expect(compareCells(1, undefined)).toBeLessThan(0);
    expect(compareCells(false, true)).toBeLessThan(0);
  });

  it("sorts row indices without touching the data; nulls stay last both ways", () => {
    expect(viewRows(result, {}, { column: "hr", dir: "asc" })).toEqual([2, 0, 4, 3, 1]);
    expect(viewRows(result, {}, { column: "hr", dir: "desc" })).toEqual([3, 0, 4, 2, 1]);
    expect(viewRows(result, {}, null)).toEqual([0, 1, 2, 3, 4]);
    expect(result.data.hr).toEqual([30, null, 12, 45, 30]);
  });
});

describe("table filter", () => {
  it("matches text case-insensitively as a substring", () => {
    expect(viewRows(result, { team: "ny" }, null)).toEqual([0, 2]);
    expect(viewRows(result, { team: "  " }, null)).toEqual([0, 1, 2, 3, 4]);
  });

  it("supports numeric comparisons, including numbers sent as strings", () => {
    expect(viewRows(result, { hr: ">=30" }, null)).toEqual([0, 3, 4]);
    expect(viewRows(result, { hr: "< 20" }, null)).toEqual([2]);
    expect(viewRows(result, { hr: "=30" }, null)).toEqual([0, 4]);
    expect(viewRows(result, { hr: "!=30" }, null)).toEqual([1, 2, 3]);
    expect(viewRows(result, { avg: ">0.3" }, null)).toEqual([2]);
  });

  it("compares text with = and != exactly (case-insensitive) and matches empty cells with 'null'", () => {
    expect(viewRows(result, { team: "=nya" }, null)).toEqual([0, 2]);
    expect(viewRows(result, { team: "!=nya" }, null)).toEqual([1, 3, 4]);
    expect(viewRows(result, { team: "null" }, null)).toEqual([3]);
    expect(viewRows(result, { hr: "null" }, null)).toEqual([1]);
  });

  it("combines filters across columns with sort", () => {
    expect(viewRows(result, { hr: ">=12", team: "n" }, { column: "hr", dir: "desc" })).toEqual([0, 4, 2]);
  });

  it("parses an empty filter as no filter", () => {
    expect(parseFilter("")).toBeNull();
    expect(parseFilter("   ")).toBeNull();
    expect(parseFilter("x")?.("box")).toBe(true);
  });

  it("treats =null / !=null as empty / not empty, and a numeric bound never passes text", () => {
    expect(viewRows(result, { hr: "=null" }, null)).toEqual([1]);
    expect(viewRows(result, { hr: "!= null" }, null)).toEqual([0, 2, 3, 4]);
    const mixed: Preview = { schema: [{ name: "v", type: "" }], data: { v: ["abc", 7, "3", null] }, row_count: 4 };
    expect(viewRows(mixed, { v: ">=5" }, null)).toEqual([1]);
    expect(viewRows(mixed, { v: "<5" }, null)).toEqual([2]);
  });

  it("does not turn overflowing numbers into Infinity", () => {
    expect(toNumber("1e999")).toBeNull();
    expect(toNumber(Infinity)).toBeNull();
    expect(toNumber(" 42 ")).toBe(42);
  });
});
