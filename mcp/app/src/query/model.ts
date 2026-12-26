// Pure model of Lake Query (CAT-242): the tool results it consumes and the
// two messages it sends the host. No DOM, no bridge: unit-testable.
import { TOOLS, previewOf, type ModelContext, type Preview } from "../model";

/** Longest SQL the editor sends (the server caps the request body at 1 MiB). */
export const MAX_SQL_LENGTH = 64 * 1024;
/** Debounce for publishing the editor SQL while typing. */
export const TYPING_PUBLISH_MS = 400;
/** Most of the SQL carried into model context. */
export const MAX_CONTEXT_SQL = 4 * 1024;
/**
 * Most rows Lake Query keeps from a result (CAT-296). Sorting, filtering and the
 * chart work on these, so it matches query_sql_datafusion's default row cap
 * rather than the Explorer preview's 200.
 */
export const LAKE_QUERY_MAX_ROWS = 1000;

/** A duration for the results bar: "12 ms" under a second, "1.23 s" / "65.0 s" above. */
export function formatMs(ms: number): string {
  if (ms < 1000) return `${Math.round(ms)} ms`;
  const s = ms / 1000;
  return `${s < 10 ? s.toFixed(2) : s.toFixed(1)} s`;
}

export interface QueryResult extends Preview {
  /** Rows the lake reported, when it told us (the app keeps at most LAKE_QUERY_MAX_ROWS). */
  total?: number;
  /** Server-side execution time the engine reported (execution_time_ms). */
  elapsedMs?: number;
  /** Round trip the app measured around tools/call (absent for a host pre-run). */
  totalMs?: number;
  /** DataFusion stopped at its row cap: more rows matched than came back. */
  truncated?: boolean;
}

/** The engine a query runs on: DuckDB (/query/sql) or DataFusion (rust-flight). */
export type Engine = "duckdb" | "datafusion";
export const DEFAULT_ENGINE: Engine = "duckdb";
export const ENGINE_LABELS: Record<Engine, string> = { duckdb: "DuckDB", datafusion: "DataFusion" };

/** Any value as an Engine; unknown or missing values are the default. */
export function engineOf(v: unknown): Engine {
  return typeof v === "string" && v.toLowerCase() === "datafusion" ? "datafusion" : DEFAULT_ENGINE;
}

/** The tool a run on `engine` calls. */
export function engineTool(engine: Engine): string {
  return engine === "datafusion" ? TOOLS.queryDataFusion : TOOLS.query;
}

function isObject(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null;
}

/** A /query/sql body as the grid consumes it; never throws on hostile input. */
export function queryResultOf(v: unknown): QueryResult {
  // previewOf keeps the full columns but caps row_count at the Explorer's 200;
  // Lake Query keeps up to LAKE_QUERY_MAX_ROWS of them instead.
  const base = previewOf(v);
  const longest = Math.max(0, ...Object.values(base.data).map((a) => a.length));
  const claimedRows = isObject(v) && typeof v.row_count === "number" && Number.isFinite(v.row_count) ? Math.max(0, Math.floor(v.row_count)) : 0;
  const preview = { ...base, row_count: Math.min(claimedRows, longest, LAKE_QUERY_MAX_ROWS) };
  const claimed = isObject(v) && typeof v.row_count === "number" && Number.isFinite(v.row_count) ? Math.max(0, Math.floor(v.row_count)) : undefined;
  const totalCount = isObject(v) && typeof v.total_count === "number" && Number.isFinite(v.total_count) ? Math.max(0, Math.floor(v.total_count)) : undefined;
  const total = totalCount !== undefined ? Math.max(totalCount, claimed ?? 0) : claimed;
  const elapsed = isObject(v) && typeof v.execution_time_ms === "number" && Number.isFinite(v.execution_time_ms) ? v.execution_time_ms : undefined;
  const truncated = isObject(v) && v.truncated === true;
  return { ...preview, ...(total !== undefined ? { total } : {}), ...(elapsed !== undefined ? { elapsedMs: elapsed } : {}), ...(truncated ? { truncated } : {}) };
}

/** open_lake_query's structuredContent: a pre-filled (and maybe pre-run) query. */
export interface Opened {
  sql: string;
  result?: QueryResult;
  /** The lake's refusal or failure when the host pre-ran the sql. */
  error?: string;
  /** The engine the host chose; absent leaves the editor's engine as it is. */
  engine?: Engine;
}

function withEngine(opened: Opened, engine: unknown): Opened {
  return engine === undefined ? opened : { ...opened, engine: engineOf(engine) };
}

export function openedOf(structured: unknown): Opened | null {
  if (!isObject(structured) || typeof structured.sql !== "string" || structured.sql === "") return null;
  const sql = structured.sql.slice(0, MAX_SQL_LENGTH);
  if (isObject(structured.result)) return withEngine({ sql, result: queryResultOf(structured.result) }, structured.engine);
  if (typeof structured.error === "string" && structured.error !== "") return withEngine({ sql, error: structured.error.slice(0, 2000) }, structured.engine);
  return withEngine({ sql }, structured.engine);
}

/** A ui/notifications/tool-input as an editor re-fill (sql and maybe engine), or null. */
export function toolInputOpened(args: unknown): Opened | null {
  const sql = toolInputSql(args);
  return sql === null ? null : withEngine({ sql }, isObject(args) ? args.engine : undefined);
}

/** The sql of a ui/notifications/tool-input (the host re-filling the editor), or null. */
export function toolInputSql(args: unknown): string | null {
  const sql = isObject(args) ? args.sql : undefined;
  return typeof sql === "string" ? sql.slice(0, MAX_SQL_LENGTH) : null;
}

export type RunState =
  | { state: "idle" }
  | { state: "running"; sql: string }
  | { state: "ready"; sql: string; result: QueryResult }
  | { state: "error"; sql: string; error: string };

/** Lake Query's context (CAT-242): the editor SQL the host routes picker clicks with, plus the last run. */
export interface QueryContext extends ModelContext {
  structuredContent: {
    sql: string;
    engine: Engine;
    status: "idle" | "ready" | "error";
    columns: { name: string; type: string }[];
    row_count?: number;
    total?: number;
    error?: string;
  };
}

/** What ui/update-model-context carries after a run (CAT-242). */
export function queryContextFor(run: RunState, editorSql: string, engine: Engine = DEFAULT_ENGINE): QueryContext {
  const sql = editorSql.slice(0, MAX_CONTEXT_SQL);
  const on = engine === DEFAULT_ENGINE ? "" : ` on ${ENGINE_LABELS[engine]}`;
  if (run.state === "ready") {
    const shown = Math.min(run.result.row_count, LAKE_QUERY_MAX_ROWS);
    const total = run.result.total ?? run.result.row_count;
    const columns = run.result.schema.map((c) => ({ name: c.name, type: c.type }));
    const more = run.result.truncated ? " (more rows matched; the engine stopped at its row cap)" : "";
    return {
      structuredContent: { sql, engine, status: "ready", columns, row_count: shown, total },
      text: `Lake Query ran the SQL below${on} and shows ${shown} of ${total} rows${more} (${columns.length} columns: ${columns.map((c) => c.name).slice(0, 20).join(", ")}).\n${sql}`,
    };
  }
  if (run.state === "error") {
    return { structuredContent: { sql, engine, status: "error", columns: [], error: run.error }, text: `Lake Query failed to run the SQL below${on}: ${run.error}\n${sql}` };
  }
  return { structuredContent: { sql, engine, status: "idle", columns: [] }, text: sql ? `Lake Query editor holds this SQL (not run yet${on}):\n${sql}` : "Lake Query editor is empty." };
}

/** The exact ui/message text of "Send to chat": the SQL as a fenced block. */
export function sendToChatText(sql: string): string {
  return "```sql\n" + sql.trim() + "\n```";
}

const count = (n: number): string => n.toLocaleString("en-US");

/** The results bar's row count: "3 rows", "first 1,000 of 59,986,052 rows", "2 shown · 3 rows". */
export function rowCountText(shown: number, loaded: number, total?: number): string {
  const base = total !== undefined && total > loaded ? `first ${count(loaded)} of ${count(total)} rows` : `${count(loaded)} ${loaded === 1 ? "row" : "rows"}`;
  return shown === loaded ? base : `${count(shown)} shown · ${base}`;
}
