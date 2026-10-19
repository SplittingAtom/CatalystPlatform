// Pure model of Lake Query (CAT-242): the tool results it consumes and the
// two messages it sends the host. No DOM, no bridge: unit-testable.
import { MAX_GRID_ROWS, previewOf, type ModelContext, type Preview } from "../model";

/** Longest SQL the editor sends (the server caps the request body at 1 MiB). */
export const MAX_SQL_LENGTH = 64 * 1024;
/** Debounce for publishing the editor SQL while typing. */
export const TYPING_PUBLISH_MS = 400;
/** Most of the SQL carried into model context. */
export const MAX_CONTEXT_SQL = 4 * 1024;

export interface QueryResult extends Preview {
  /** Rows the lake reported, when it told us (the grid shows at most MAX_GRID_ROWS). */
  total?: number;
  elapsedMs?: number;
}

function isObject(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null;
}

/** A /query/sql body as the grid consumes it; never throws on hostile input. */
export function queryResultOf(v: unknown): QueryResult {
  const preview = previewOf(v);
  const claimed = isObject(v) && typeof v.row_count === "number" && Number.isFinite(v.row_count) ? Math.max(0, Math.floor(v.row_count)) : undefined;
  const totalCount = isObject(v) && typeof v.total_count === "number" && Number.isFinite(v.total_count) ? Math.max(0, Math.floor(v.total_count)) : undefined;
  const total = totalCount !== undefined ? Math.max(totalCount, claimed ?? 0) : claimed;
  const elapsed = isObject(v) && typeof v.execution_time_ms === "number" && Number.isFinite(v.execution_time_ms) ? v.execution_time_ms : undefined;
  return { ...preview, ...(total !== undefined ? { total } : {}), ...(elapsed !== undefined ? { elapsedMs: elapsed } : {}) };
}

/** open_lake_query's structuredContent: a pre-filled (and maybe pre-run) query. */
export interface Opened {
  sql: string;
  result?: QueryResult;
  /** The lake's refusal or failure when the host pre-ran the sql. */
  error?: string;
}

export function openedOf(structured: unknown): Opened | null {
  if (!isObject(structured) || typeof structured.sql !== "string" || structured.sql === "") return null;
  const sql = structured.sql.slice(0, MAX_SQL_LENGTH);
  if (isObject(structured.result)) return { sql, result: queryResultOf(structured.result) };
  if (typeof structured.error === "string" && structured.error !== "") return { sql, error: structured.error.slice(0, 2000) };
  return { sql };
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
    status: "idle" | "ready" | "error";
    columns: { name: string; type: string }[];
    row_count?: number;
    total?: number;
    error?: string;
  };
}

/** What ui/update-model-context carries after a run (CAT-242). */
export function queryContextFor(run: RunState, editorSql: string): QueryContext {
  const sql = editorSql.slice(0, MAX_CONTEXT_SQL);
  if (run.state === "ready") {
    const shown = Math.min(run.result.row_count, MAX_GRID_ROWS);
    const total = run.result.total ?? run.result.row_count;
    const columns = run.result.schema.map((c) => ({ name: c.name, type: c.type }));
    return {
      structuredContent: { sql, status: "ready", columns, row_count: shown, total },
      text: `Lake Query ran the SQL below and shows ${shown} of ${total} rows (${columns.length} columns: ${columns.map((c) => c.name).slice(0, 20).join(", ")}).\n${sql}`,
    };
  }
  if (run.state === "error") {
    return { structuredContent: { sql, status: "error", columns: [], error: run.error }, text: `Lake Query failed to run the SQL below: ${run.error}\n${sql}` };
  }
  return { structuredContent: { sql, status: "idle", columns: [] }, text: sql ? `Lake Query editor holds this SQL (not run yet):\n${sql}` : "Lake Query editor is empty." };
}

/** The exact ui/message text of "Send to chat": the SQL as a fenced block. */
export function sendToChatText(sql: string): string {
  return "```sql\n" + sql.trim() + "\n```";
}
