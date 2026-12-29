// Pure chart model of Lake Query (CAT-296): which columns a chart can use and
// the ECharts option for a config, mirroring the Catalyst Query tool's chart
// view (bar, line, pie, heatmap). No DOM, no ECharts import: unit-testable.
import { cellText } from "../model";
import { compareCells, toNumber } from "./table";

export type ChartType = "bar" | "line" | "pie" | "heatmap";
export type XSort = "none" | "asc" | "desc";

export const CHART_TYPES: readonly { type: ChartType; label: string }[] = [
  { type: "bar", label: "Bar" },
  { type: "line", label: "Line" },
  { type: "pie", label: "Pie" },
  { type: "heatmap", label: "Heat" },
];

/** The Catalyst Query tool's series palette (chart-options-panel.tsx). */
export const PRESET_COLORS: readonly string[] = [
  "#5470c6", "#91cc75", "#fac858", "#ee6666", "#73c0de", "#3ba272", "#fc8452", "#9a60b4",
  "#ea7ccc", "#7aa2f7", "#9ece6a", "#e0af68", "#f7768e", "#7dcfff", "#bb9af7", "#ff9e64",
];

export interface ChartConfig {
  type: ChartType;
  /** Category axis (bar/line/heatmap) or slice label (pie). */
  x: string | null;
  /** One series per numeric column (bar/line). */
  ys: string[];
  /** The row category of a heatmap (its own field, so switching type never turns it into a series). */
  yCategory: string | null;
  /** The measure of a pie or heatmap. */
  value: string | null;
  xSort: XSort;
  legend: boolean;
  smooth: boolean;
  stacked: boolean;
  /** Series colour overrides by column name. */
  colors: Readonly<Record<string, string>>;
}

/** Colours the option needs from the host theme (ECharts cannot read CSS variables). */
export interface ChartTheme {
  fg: string;
  fg2: string;
  line: string;
}

type Column = { name: string; type: string };
type Columns = Readonly<Record<string, readonly unknown[]>>;

// The base type name (before any "(p,s)" or space), e.g. decimal(38,2) -> decimal.
const NUMERIC_BASE = /^(u?int(8|16|32|64|128)?|u?integer|u?bigint|u?smallint|u?tinyint|u?hugeint|long|short|byte|double|float(4|8|16|32|64)?|real|decimal|numeric|number)$/i;
const NON_NUMERIC_TYPE = /string|char|text|date|time|bool|binary|blob|uuid|list|array|struct|map|json|interval|point|geometry/i;

/** True when a column holds numbers: from its declared type, else from its values. */
export function isNumericColumn(col: Column, values: readonly unknown[]): boolean {
  const type = col.type.trim();
  // Containers (INTEGER[], list<bigint>, STRUCT(a INT), MAP(...)) are never plotted as numbers.
  if (/[[<]/.test(type) || NON_NUMERIC_TYPE.test(type)) return false;
  if (NUMERIC_BASE.test(type.split(/[\s(]/)[0] ?? "")) return true;
  const present = values.filter((v) => v !== null && v !== undefined);
  return present.length > 0 && present.every((v) => toNumber(v) !== null);
}

export function numericColumns(schema: readonly Column[], columns: Columns): string[] {
  return schema.filter((c) => isNumericColumn(c, columns[c.name] ?? [])).map((c) => c.name);
}

const TEMPORAL_TYPE = /date|time/i;
/** Numeric columns that are really dimensions (year_id, month, ts…): an axis, never a measure. */
const TEMPORAL_NAME = /(^|_)(year|yr|month|mon|week|day|date|quarter|qtr|hour|ts|time|period)(_?id)?($|_)/i;

/**
 * A sensible first chart: X = a date/time column, else a year/month-like
 * numeric column, else the first non-numeric one; Y and value = the first
 * numeric column that is not a dimension.
 */
export function defaultChartConfig(schema: readonly Column[], columns: Columns): ChartConfig {
  const numeric = numericColumns(schema, columns);
  const timeLike = (c: Column) => TEMPORAL_TYPE.test(c.type) || TEMPORAL_NAME.test(c.name);
  const x =
    schema.find((c) => TEMPORAL_TYPE.test(c.type))?.name ??
    schema.find((c) => TEMPORAL_NAME.test(c.name))?.name ??
    schema.find((c) => !numeric.includes(c.name))?.name ??
    schema[0]?.name ??
    null;
  const measures = schema.filter((c) => numeric.includes(c.name) && c.name !== x);
  const y = (measures.find((c) => !timeLike(c)) ?? measures[0])?.name ?? null;
  const yCategory = schema.find((c) => c.name !== x && !numeric.includes(c.name))?.name ?? null;
  return { type: "bar", x, ys: y ? [y] : [], yCategory, value: y, xSort: "none", legend: true, smooth: false, stacked: false, colors: {} };
}

export function seriesColor(cfg: ChartConfig, name: string, index: number): string {
  return cfg.colors[name] ?? PRESET_COLORS[index % PRESET_COLORS.length] ?? "#5470c6";
}

const num = (v: unknown): number | null => toNumber(v);

/** Row order for the X axis: as returned, or sorted by the X cells (stable). */
function order(xs: readonly unknown[], sort: XSort): number[] {
  const idx = xs.map((_, i) => i);
  if (sort === "none") return idx;
  const sign = sort === "asc" ? 1 : -1;
  return idx.sort((a, b) => sign * compareCells(xs[a], xs[b]) || a - b);
}

/** Sums `values` per key in first-seen key order. */
function sumBy(keys: readonly string[], values: readonly unknown[]): Map<string, number> {
  const out = new Map<string, number>();
  keys.forEach((k, i) => {
    const n = num(values[i]);
    if (n !== null) out.set(k, (out.get(k) ?? 0) + n);
  });
  return out;
}

const unique = (xs: readonly string[]): string[] => [...new Set(xs)];

function base(theme: ChartTheme) {
  return {
    backgroundColor: "transparent",
    animationDuration: 300,
    textStyle: { color: theme.fg },
    // Plain-text tooltips: query values are never parsed as HTML.
    tooltip: { renderMode: "richText", confine: true },
  };
}

function axis(theme: ChartTheme, data?: string[]) {
  return {
    ...(data ? { type: "category", data } : { type: "value" }),
    axisLabel: { color: theme.fg2, hideOverlap: true },
    axisLine: { lineStyle: { color: theme.line } },
    splitLine: { lineStyle: { color: theme.line } },
  };
}

/** The ECharts option for `cfg`, or null when the config cannot draw anything yet. */
export function buildChartOption(cfg: ChartConfig, schema: readonly Column[], columns: Columns, theme: ChartTheme): object | null {
  if (!cfg.x || !(cfg.x in columns)) return null;
  const xsRaw = columns[cfg.x] ?? [];
  const legend = { show: cfg.legend, type: "scroll", textStyle: { color: theme.fg2 }, top: 0 };

  if (cfg.type === "pie") {
    if (!cfg.value || !(cfg.value in columns)) return null;
    const sums = sumBy(xsRaw.map(cellText), columns[cfg.value] ?? []);
    return {
      ...base(theme),
      tooltip: { ...base(theme).tooltip, trigger: "item" },
      legend,
      color: [...PRESET_COLORS],
      series: [{ type: "pie", name: cfg.value, radius: ["35%", "70%"], top: cfg.legend ? 28 : 0, data: [...sums].map(([name, value]) => ({ name, value })) }],
    };
  }

  if (cfg.type === "heatmap") {
    const ycol = cfg.yCategory;
    if (!ycol || !(ycol in columns) || !cfg.value || !(cfg.value in columns)) return null;
    const xs = xsRaw.map(cellText);
    const ys = (columns[ycol] ?? []).map(cellText);
    const xCats = unique(xs);
    const yCats = unique(ys);
    const sums = sumBy(xs.map((x, i) => `${xCats.indexOf(x)}\u0000${yCats.indexOf(ys[i] ?? "")}`), columns[cfg.value] ?? []);
    const data = [...sums].map(([k, v]) => [...k.split("\u0000").map(Number), v]);
    const values = data.map((d) => d[2] ?? 0);
    return {
      ...base(theme),
      tooltip: { ...base(theme).tooltip, trigger: "item" },
      grid: { left: 8, right: 8, top: 8, bottom: 56, containLabel: true },
      xAxis: axis(theme, xCats),
      yAxis: axis(theme, yCats),
      visualMap: { min: values.length ? Math.min(...values) : 0, max: values.length ? Math.max(...values) : 0, calculable: true, orient: "horizontal", left: "center", bottom: 0, textStyle: { color: theme.fg2 } },
      series: [{ type: "heatmap", name: cfg.value, data }],
    };
  }

  const numeric = numericColumns(schema, columns);
  const ys = cfg.ys.filter((y) => y in columns && numeric.includes(y));
  if (ys.length === 0) return null;
  const rows = order(xsRaw, cfg.xSort);
  const categories = rows.map((i) => cellText(xsRaw[i]));
  return {
    ...base(theme),
    tooltip: { ...base(theme).tooltip, trigger: "axis" },
    legend,
    grid: { left: 8, right: 16, top: cfg.legend ? 32 : 12, bottom: categories.length > 50 ? 40 : 8, containLabel: true },
    xAxis: axis(theme, categories),
    yAxis: axis(theme),
    ...(categories.length > 50 ? { dataZoom: [{ type: "inside" }, { type: "slider", height: 16, bottom: 8 }] } : {}),
    series: ys.map((y, i) => ({
      type: cfg.type,
      name: y,
      data: rows.map((r) => num(columns[y]?.[r])),
      itemStyle: { color: seriesColor(cfg, y, i) },
      ...(cfg.type === "line" ? { smooth: cfg.smooth, showSymbol: categories.length <= 100 } : {}),
      ...(cfg.stacked ? { stack: "total" } : {}),
    })),
  };
}
