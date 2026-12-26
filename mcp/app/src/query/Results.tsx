import { useEffect, useMemo, useRef, useState } from "preact/hooks";
import { QIcon } from "./icons";
import { buildChartOption, defaultChartConfig, numericColumns, type ChartConfig, type ChartTheme } from "./chart";
import { ChartOptions } from "./ChartOptions";
import { ChartView } from "./ChartView";
import { ENGINE_LABELS, formatMs, rowCountText, type Engine, type QueryResult } from "./model";
import { ResultsTable } from "./ResultsTable";
import { nextSort, pickRows, viewRows, type Filters, type SortState } from "./table";

export type View = "table" | "chart";

/** Filters apply this long after the last keystroke (1,000 rows re-render per change). */
const FILTER_DEBOUNCE_MS = 150;

const FALLBACK_THEME: ChartTheme = { fg: "#1c1917", fg2: "#57534e", line: "#e7e5e4" };

/**
 * The host theme's colours for ECharts. Hosts may hand over CSS-only values
 * such as light-dark(...) that a canvas cannot parse, so they are read back
 * from a probe element styled with the variables (query.css .theme-probe),
 * whose computed colours are always plain rgb().
 */
function readTheme(probe: HTMLElement | null): ChartTheme {
  const css = probe && typeof getComputedStyle === "function" ? getComputedStyle(probe) : null;
  // rgba(…, 0) means the variable was unset (transparent): use the fallback instead.
  const pick = (value: string | undefined, fallback: string) =>
    value && value.startsWith("rgb") && !/,\s*0(\.0+)?\)$/.test(value) ? value : fallback;
  return {
    fg: pick(css?.color, FALLBACK_THEME.fg),
    fg2: pick(css?.backgroundColor, FALLBACK_THEME.fg2),
    line: pick(css?.borderTopColor, FALLBACK_THEME.line),
  };
}

/**
 * One result (CAT-296): a bar with the row count, server and total time, the
 * engine and a Table | Chart toggle, over either the sortable/filterable table
 * or a full-width chart of the rows the table shows. Mount it with a fresh key
 * per result so sort and filters start over; the view and (when its columns
 * still exist) the last chart settings carry over from the previous result.
 */
interface Props {
  result: QueryResult;
  /** The engine that produced this result. */
  engine: Engine;
  view: View;
  onView: (v: View) => void;
  initialChart: ChartConfig | null;
  onChart: (c: ChartConfig) => void;
}

/** The previous chart settings if every column they name is still in the result, else the defaults. */
function startingChart(prev: ChartConfig | null, result: QueryResult): ChartConfig {
  const names = new Set(result.schema.map((c) => c.name));
  const fits = (n: string | null) => n === null || names.has(n);
  if (prev && prev.x !== null && fits(prev.x) && fits(prev.value) && fits(prev.yCategory) && prev.ys.every(fits)) return prev;
  return defaultChartConfig(result.schema, result.data);
}

export function Results({ result, engine, view, onView, initialChart, onChart }: Props) {
  const [sort, setSort] = useState<SortState | null>(null);
  const [filterText, setFilterText] = useState<Filters>({}); // what the boxes show
  const [filters, setFilters] = useState<Filters>({}); // what is applied (debounced)
  const [chart, setChartState] = useState<ChartConfig>(() => startingChart(initialChart, result));
  const setChart = (c: ChartConfig) => {
    setChartState(c);
    onChart(c);
  };
  const [optionsOpen, setOptionsOpen] = useState(false);
  const probe = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    const t = setTimeout(() => setFilters(filterText), FILTER_DEBOUNCE_MS);
    return () => clearTimeout(t);
  }, [filterText]);

  const rows = useMemo(() => viewRows(result, filters, sort), [result, filters, sort]);
  const numeric = useMemo(() => numericColumns(result.schema, result.data), [result]);
  const option = useMemo(
    () => (view === "chart" ? buildChartOption(chart, result.schema, pickRows(result, rows), readTheme(probe.current)) : null),
    [view, chart, result, rows],
  );

  const filtered = Object.values(filterText).some((f) => f.trim() !== "");
  const clearFilters = () => {
    setFilterText({});
    setFilters({});
  };
  return (
    <>
      <span ref={probe} class="theme-probe" aria-hidden="true" />
      <div class="results-bar">
        <span class="count" role="status">{rowCountText(rows.length, result.row_count, result.total)}</span>
        {result.elapsedMs !== undefined && <span class="muted small" title="Execution time the engine reported">{`Server ${formatMs(result.elapsedMs)}`}</span>}
        {result.totalMs !== undefined && <span class="muted small" title="Round trip measured by the app, including the MCP hop">{`Total ${formatMs(result.totalMs)}`}</span>}
        <span class={`engine-badge ${engine}`}><QIcon name={engine === "datafusion" ? "zap" : "cpu"} title={ENGINE_LABELS[engine]} /> {ENGINE_LABELS[engine]}</span>
        {filtered && view === "table" && (
          <button type="button" class="ghost small" onClick={clearFilters}>Clear filters</button>
        )}
        <span class="spacer" />
        {view === "chart" && (
          <button type="button" class={`ghost co-toggle ${optionsOpen ? "on" : ""}`} aria-expanded={optionsOpen} aria-controls="lq-chart-options" aria-label="Chart options"
            onClick={() => setOptionsOpen((o) => !o)}>
            <QIcon name="sliders" title="Chart options" /> Chart options
          </button>
        )}
        <div class="seg view-toggle" role="group" aria-label="View">
          <button type="button" class={view === "table" ? "on" : ""} aria-pressed={view === "table"} aria-label="Table" onClick={() => onView("table")}>
            <QIcon name="table" title="Table" /> Table
          </button>
          <button type="button" class={view === "chart" ? "on" : ""} aria-pressed={view === "chart"} aria-label="Chart" onClick={() => onView("chart")}>
            <QIcon name="chart" title="Chart" /> Chart
          </button>
        </div>
      </div>
      {result.truncated && (
        <p class="muted small" role="status">More rows matched than the engine returned. Add a LIMIT or aggregate.</p>
      )}
      {view === "table" ? (
        <ResultsTable result={result} rows={rows} sort={sort} filters={filterText}
          onSort={(c) => setSort((s) => nextSort(s, c))} onFilter={(c, t) => setFilterText((f) => ({ ...f, [c]: t }))} />
      ) : (
        <div class="chart-area">
          {optionsOpen && (
            <ChartOptions config={chart} columns={result.schema.map((c) => c.name)} numeric={numeric} onChange={setChart} onClose={() => setOptionsOpen(false)} />
          )}
          <ChartView option={option}
            empty={rows.length === 0 ? "No rows to chart." : "Open Chart options and pick the columns to plot."} />
        </div>
      )}
    </>
  );
}
