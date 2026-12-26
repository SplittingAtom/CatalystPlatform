import { describe, expect, it } from "vitest";
import { buildChartOption, defaultChartConfig, isNumericColumn, type ChartConfig } from "../src/query/chart";

const schema = [{ name: "year", type: "int" }, { name: "lg", type: "string" }, { name: "hr", type: "long" }, { name: "so", type: "long" }];
const columns = { year: [2001, 2000, 2001, 2000], lg: ["AL", "AL", "NL", "NL"], hr: [10, 20, 30, null], so: [5, 6, 7, 8] };
const theme = { fg: "#111", fg2: "#555", line: "#ddd" };

describe("chart model", () => {
  it("classifies numeric columns from the type, or from the values", () => {
    expect(isNumericColumn({ name: "hr", type: "long" }, [1])).toBe(true);
    expect(isNumericColumn({ name: "d", type: "decimal(10,2)" }, ["1.50"])).toBe(true);
    expect(isNumericColumn({ name: "x", type: "" }, ["1", 2, null])).toBe(true);
    expect(isNumericColumn({ name: "lg", type: "string" }, ["AL"])).toBe(false);
    for (const type of ["interval", "point", "INTEGER[]", "STRUCT(a INTEGER)", "MAP(VARCHAR, INT)", "list<bigint>"]) {
      expect(isNumericColumn({ name: "c", type }, [1])).toBe(false);
    }
    for (const type of ["int64", "BIGINT", "Float64", "uint8", "HUGEINT", "decimal(38,2)", "double precision"]) {
      expect(isNumericColumn({ name: "c", type }, [])).toBe(true);
    }
  });

  it("defaults X to a time-like column (else the first non-numeric) and Y to the first measure", () => {
    // year is numeric but a dimension: X, never a series
    expect(defaultChartConfig(schema, columns)).toMatchObject({ type: "bar", x: "year", ys: ["hr"], value: "hr", xSort: "none", legend: true });
    const dated = [{ name: "lg", type: "string" }, { name: "day", type: "date" }, { name: "n", type: "long" }];
    expect(defaultChartConfig(dated, { lg: ["AL"], day: ["2024-01-01"], n: [1] })).toMatchObject({ x: "day", ys: ["n"] });
    const plain = [{ name: "team", type: "string" }, { name: "hr", type: "long" }];
    expect(defaultChartConfig(plain, { team: ["NYA"], hr: [1] })).toMatchObject({ x: "team", ys: ["hr"] });
    expect(defaultChartConfig([{ name: "a", type: "int" }, { name: "b", type: "int" }], { a: [1], b: [2] })).toMatchObject({ x: "a", ys: ["b"] });
  });

  it("builds a bar/line option with one series per Y, plain-text tooltips and stacking", () => {
    const cfg: ChartConfig = { ...defaultChartConfig(schema, columns), x: "year", ys: ["hr", "so"], stacked: true };
    const o = buildChartOption(cfg, schema, columns, theme) as any;
    expect(o.xAxis.data).toEqual(["2001", "2000", "2001", "2000"]);
    expect(o.series.map((s: any) => [s.type, s.name, s.stack])).toEqual([["bar", "hr", "total"], ["bar", "so", "total"]]);
    expect(o.series[0].data).toEqual([10, 20, 30, null]);
    expect(o.tooltip.renderMode).toBe("richText");
    expect(o.legend.show).toBe(true);
    const line = buildChartOption({ ...cfg, type: "line", smooth: true, stacked: false }, schema, columns, theme) as any;
    expect(line.series[0]).toMatchObject({ type: "line", smooth: true });
    expect(line.series[0].stack).toBeUndefined();
  });

  it("sorts the X axis when asked, carrying every series along", () => {
    const o = buildChartOption({ ...defaultChartConfig(schema, columns), x: "year", ys: ["so"], xSort: "asc" }, schema, columns, theme) as any;
    expect(o.xAxis.data).toEqual(["2000", "2000", "2001", "2001"]);
    expect(o.series[0].data).toEqual([6, 8, 5, 7]);
  });

  it("builds a pie that sums the value per label", () => {
    const o = buildChartOption({ ...defaultChartConfig(schema, columns), type: "pie", x: "lg", value: "so" }, schema, columns, theme) as any;
    expect(o.series[0].type).toBe("pie");
    expect(o.series[0].data).toEqual([{ name: "AL", value: 11 }, { name: "NL", value: 15 }]);
  });

  it("builds a heatmap of X by the first Y category, summing the value", () => {
    expect(defaultChartConfig(schema, columns).yCategory).toBe("lg");
    const o = buildChartOption({ ...defaultChartConfig(schema, columns), type: "heatmap", x: "year", yCategory: "lg", value: "so" }, schema, columns, theme) as any;
    expect(o.xAxis.data).toEqual(["2001", "2000"]);
    expect(o.yAxis.data).toEqual(["AL", "NL"]);
    expect(o.series[0].data).toEqual([[0, 0, 5], [1, 0, 6], [0, 1, 7], [1, 1, 8]]);
    expect(o.visualMap).toMatchObject({ min: 5, max: 8 });
  });

  it("keeps the heatmap's row category out of the series, and bar/line plot only numeric series", () => {
    const heat = { ...defaultChartConfig(schema, columns), type: "heatmap" as const, x: "year", yCategory: "lg", value: "so" };
    const asLine = buildChartOption({ ...heat, type: "line" }, schema, columns, theme) as any;
    expect(asLine.series.map((s: any) => s.name)).toEqual(["hr"]); // the heatmap did not touch ys
    const mixed = buildChartOption({ ...heat, type: "bar", ys: ["lg", "so"] }, schema, columns, theme) as any;
    expect(mixed.series.map((s: any) => s.name)).toEqual(["so"]); // a text column is never a series
  });

  it("returns null when the config cannot draw anything", () => {
    expect(buildChartOption({ ...defaultChartConfig(schema, columns), x: null }, schema, columns, theme)).toBeNull();
    expect(buildChartOption({ ...defaultChartConfig(schema, columns), ys: [] }, schema, columns, theme)).toBeNull();
    expect(buildChartOption({ ...defaultChartConfig(schema, columns), type: "pie", value: null }, schema, columns, theme)).toBeNull();
  });
});
