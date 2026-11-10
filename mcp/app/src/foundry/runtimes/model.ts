// Pure model of Foundry Runtimes (CAT-249): guards for the untrusted
// structuredContent of open_runtimes, get_runtimes_metrics and the two
// lifecycle tools, the live-reading merge, the meter arithmetic and the model
// context the app publishes. No DOM, no bridge: unit-testable.
import type { ModelContext } from "../../model";
import { figure } from "../stats/model";

export const RUNTIMES_TOOL = "open_runtimes";
export const METRICS_TOOL = "get_runtimes_metrics";
export const START_TOOL = "start_runtime";
export const STOP_TOOL = "stop_runtime";
/** Live-metrics poll period while Auto is on and the app is visible (CAT-249). */
export const METRICS_POLL_MS = 10_000;
/** One metrics poll this long after a successful start or stop. */
export const ACTION_FOLLOW_UP_MS = 2_000;
/** get_runtimes_metrics accepts at most this many ids per call. */
export const MAX_METRICS_IDS = 24;
/** Most batches one poll sends: every batch costs the server a list call as its visibility gate (review CAT-249). */
export const MAX_METRICS_BATCHES = 2;
/** The model context lists at most this many Runtimes. */
export const MAX_CONTEXT_RUNTIMES = 50;

const MAX_NAME = 200;
const MAX_PROJECT_REF = 201;
const MAX_TEXT = 500;
const MAX_CPUS = 1024;
// Same rules as ../model.ts and foundry-mcp's own validation.
const WORKSPACE_REF = /^[a-z0-9][a-z0-9._-]{0,99}$/;
const PROJECT_REF = /^[a-z0-9][a-z0-9._-]{0,99}\/[A-Za-z0-9._-]{1,100}$/;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const SLUG = /^[a-z0-9][a-z0-9-]{1,62}$/;
const TOKEN = /^[a-z_]{1,32}$/;

const STARTABLE = new Set(["stopped", "paused"]);
const IDLE = STARTABLE;
const TRANSITIONAL = new Set(["starting", "stopping", "provisioning", "pending", "terminating"]);

export interface WorkspaceOption {
  ref: string;
  /** The name, or the ref when the name is missing or unusable. */
  name: string;
}

/** The latest get_runtimes_metrics reading of one Runtime. */
export interface Live {
  cpuMillicores?: number;
  memoryMib?: number;
  cpus?: number;
  memoryMb?: number;
  error?: string;
}

export interface Runtime {
  id: string;
  name: string;
  /** A status token; "unknown" when the server sent none usable. */
  status: string;
  type?: string;
  statusMessage?: string;
  workspaceRef?: string;
  projectRef?: string;
  container?: string;
  containerSlug?: string;
  cpus?: number;
  memoryMb?: number;
  mine: boolean;
  live?: Live;
}

export interface Reading extends Live {
  runtimeId: string;
  status?: string;
}

export interface Opened {
  workspaces: WorkspaceOption[];
  /** "" when the caller has no workspace. */
  workspaceRef: string;
  runtimes: Runtime[];
  count: number;
  truncated: boolean;
  identity?: "super_admin" | "member" | "none";
  reason?: string;
}

function isObject(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function rowsOf(v: unknown, key: string): Record<string, unknown>[] {
  const list = isObject(v) ? v[key] : undefined;
  return Array.isArray(list) ? list.filter(isObject) : [];
}

// eslint-disable-next-line no-control-regex -- control characters are exactly what is stripped
const CONTROL = /[\u0000-\u001f\u007f]/g;

/** A one-line text field: control characters stripped, trimmed, bounded; undefined when unusable. */
function lineOf(v: unknown, max: number): string | undefined {
  if (typeof v !== "string") return undefined;
  const s = v.replace(CONTROL, "").trim();
  return s !== "" && s.length <= max ? s : undefined;
}

function amount(v: unknown, max = Number.MAX_SAFE_INTEGER): number | undefined {
  return typeof v === "number" && Number.isFinite(v) && v >= 0 && v <= max ? v : undefined;
}

function positiveInt(v: unknown): number | undefined {
  return Number.isInteger(v) && (v as number) > 0 && (v as number) <= Number.MAX_SAFE_INTEGER ? (v as number) : undefined;
}

function token(v: unknown): string | undefined {
  return typeof v === "string" && TOKEN.test(v) ? v : undefined;
}

/** Drops undefined values so a projection only carries what was reported. */
function defined<T extends Record<string, unknown>>(o: T): T {
  return Object.fromEntries(Object.entries(o).filter(([, v]) => v !== undefined)) as T;
}

/** One Runtime row, or null when its id or name is unusable. */
function runtimeOf(r: Record<string, unknown>): Runtime | null {
  if (typeof r.id !== "string" || !UUID.test(r.id)) return null;
  const name = lineOf(r.name, MAX_NAME);
  if (name === undefined) return null;
  const projectRef = lineOf(r.project_ref, MAX_PROJECT_REF);
  const cpus = amount(r.cpus, MAX_CPUS);
  return defined({
    id: r.id,
    name,
    status: token(r.status) ?? "unknown",
    type: token(r.type),
    statusMessage: lineOf(r.status_message, MAX_TEXT),
    workspaceRef: typeof r.workspace_ref === "string" && WORKSPACE_REF.test(r.workspace_ref) ? r.workspace_ref : undefined,
    projectRef: projectRef !== undefined && PROJECT_REF.test(projectRef) ? projectRef : undefined,
    container: lineOf(r.container, MAX_NAME),
    containerSlug: typeof r.container_slug === "string" && SLUG.test(r.container_slug) ? r.container_slug : undefined,
    cpus: cpus !== undefined && cpus > 0 ? cpus : undefined,
    memoryMb: positiveInt(r.memory_mb),
    mine: r.mine === true,
  });
}

/** The Runtimes of a structuredContent that carries a "runtimes" list; never throws. */
export function runtimesOf(structured: unknown): Runtime[] {
  return rowsOf(structured, "runtimes").map(runtimeOf).filter((r): r is Runtime => r !== null);
}

function workspaceOptionOf(w: Record<string, unknown>): WorkspaceOption | null {
  if (typeof w.ref !== "string" || !WORKSPACE_REF.test(w.ref)) return null;
  return { ref: w.ref, name: lineOf(w.name, MAX_NAME) ?? w.ref };
}

const IDENTITIES = ["super_admin", "member", "none"] as const;

/** open_runtimes' result as the app consumes it; null when it is not an object. Never throws. */
export function openedOf(structured: unknown): Opened | null {
  if (!isObject(structured)) return null;
  const s = structured;
  const runtimes = runtimesOf(s);
  const identity = IDENTITIES.find((i) => i === s.identity);
  const reason = lineOf(s.reason, MAX_TEXT);
  const count = Number.isInteger(s.count) && (s.count as number) >= 0 ? (s.count as number) : runtimes.length;
  return {
    workspaces: rowsOf(s, "workspaces").map(workspaceOptionOf).filter((w): w is WorkspaceOption => w !== null),
    workspaceRef: typeof s.workspace_ref === "string" && WORKSPACE_REF.test(s.workspace_ref) ? s.workspace_ref : "",
    runtimes,
    count,
    truncated: s.truncated === true,
    ...(identity !== undefined ? { identity } : {}),
    ...(reason !== undefined ? { reason } : {}),
  };
}

function readingOf(r: Record<string, unknown>): Reading | null {
  if (typeof r.runtime_id !== "string" || !UUID.test(r.runtime_id)) return null;
  const cpus = amount(r.cpus, MAX_CPUS);
  return defined({
    runtimeId: r.runtime_id,
    status: token(r.status),
    cpuMillicores: amount(r.cpu_millicores),
    memoryMib: amount(r.memory_mib),
    cpus: cpus !== undefined && cpus > 0 ? cpus : undefined,
    memoryMb: positiveInt(r.memory_mb),
    error: lineOf(r.error, MAX_TEXT),
  });
}

/** get_runtimes_metrics' readings; never throws on hostile input. */
export function readingsOf(structured: unknown): Reading[] {
  return rowsOf(structured, "readings").map(readingOf).filter((r): r is Reading => r !== null);
}

/** The Runtime a successful start_runtime / stop_runtime returned, or null. */
export function lifecycleRuntimeOf(structured: unknown): Runtime | null {
  return isObject(structured) && isObject(structured.runtime) ? runtimeOf(structured.runtime) : null;
}

/**
 * Attaches each reading to its Runtime (a reading's status is fresher than the
 * list's, so it wins). Returns a new array; rows without a reading keep their
 * identity, the inputs are never modified.
 */
export function mergeReadings(runtimes: readonly Runtime[], readings: readonly Reading[]): Runtime[] {
  const byId = new Map(readings.map((r) => [r.runtimeId, r] as const));
  return runtimes.map((rt) => {
    const r = byId.get(rt.id);
    if (!r) return rt;
    const { runtimeId: _id, status, ...live } = r;
    return { ...rt, status: status ?? rt.status, live };
  });
}

/** Start is offered for a stopped or paused Runtime only. */
export function canStart(status: string): boolean {
  return STARTABLE.has(status);
}

/** Stop is offered for a ready Runtime only. */
export function canStop(status: string): boolean {
  return status === "ready";
}

/** Stopped and paused Runtimes show quiet, empty meters. */
export function isIdle(status: string): boolean {
  return IDLE.has(status);
}

/** The badge classes of a status (CAT-249). */
export function statusClass(status: string): string {
  if (status === "ready" || status === "error" || IDLE.has(status)) return `status-${status}`;
  if (TRANSITIONAL.has(status)) return `status-${status} transitional`;
  return "status-other";
}

/** used / limit as a percentage clamped to 0..100; undefined when either is missing or the limit is not positive. */
export function percent(used: number | undefined, limit: number | undefined): number | undefined {
  if (used === undefined || limit === undefined || !Number.isFinite(used) || !Number.isFinite(limit) || limit <= 0) return undefined;
  return Math.min(100, Math.max(0, (used / limit) * 100));
}

/** The CPU limit in millicores: the reading's cpus, else the row's. */
export function cpuLimitMillicores(rt: Runtime): number | undefined {
  const cpus = rt.live?.cpus ?? rt.cpus;
  return cpus !== undefined ? cpus * 1000 : undefined;
}

/** The memory limit in MB (≈ MiB for display): the reading's, else the row's. */
export function memLimitMb(rt: Runtime): number | undefined {
  return rt.live?.memoryMb ?? rt.memoryMb;
}

/** True when the Runtime has a usable live reading (numbers, no error). */
export function hasLive(rt: Runtime): boolean {
  const l = rt.live;
  return l !== undefined && l.error === undefined && (l.cpuMillicores !== undefined || l.memoryMib !== undefined);
}

/** "123 m / 1000 m", or "—" without a usable reading. */
export function cpuText(rt: Runtime): string {
  const used = rt.live?.error === undefined ? rt.live?.cpuMillicores : undefined;
  if (used === undefined) return "—";
  const limit = cpuLimitMillicores(rt);
  return limit !== undefined ? `${Math.round(used)} m / ${Math.round(limit)} m` : `${Math.round(used)} m`;
}

/** "412 / 2048 MB", or "—" without a usable reading. */
export function memText(rt: Runtime): string {
  const used = rt.live?.error === undefined ? rt.live?.memoryMib : undefined;
  if (used === undefined) return "—";
  const limit = memLimitMb(rt);
  return limit !== undefined ? `${Math.round(used)} / ${limit} MB` : `${Math.round(used)} MB`;
}

/** Runtimes per status, e.g. { ready: 3, stopped: 2 }. */
export function countByStatus(runtimes: readonly Runtime[]): Record<string, number> {
  return runtimes.reduce<Record<string, number>>((acc, r) => ({ ...acc, [r.status]: (acc[r.status] ?? 0) + 1 }), {});
}

/** "Foundry workspace acme: 5 Runtimes (3 ready, 2 stopped)." */
export function summaryText(workspaceRef: string, runtimes: readonly Runtime[]): string {
  if (workspaceRef === "") return "Foundry: no workspaces for this account.";
  const n = runtimes.length;
  if (n === 0) return `Foundry workspace ${workspaceRef}: no Runtimes.`;
  const parts = Object.entries(countByStatus(runtimes))
    .sort(([a, x], [b, y]) => y - x || a.localeCompare(b))
    .map(([status, c]) => `${c} ${status}`);
  return `Foundry workspace ${workspaceRef}: ${n} ${n === 1 ? "Runtime" : "Runtimes"} (${parts.join(", ")}).`;
}

export interface LiveTotals {
  running: number;
  cpuCoresUsed: number;
  cpuCoresLimit: number;
  memoryGbUsed: number;
  memoryGbLimit: number;
}

/** Totals over the Runtimes with a usable live reading. */
export function liveTotals(runtimes: readonly Runtime[]): LiveTotals {
  return runtimes.filter(hasLive).reduce<LiveTotals>(
    (t, r) => ({
      running: t.running + 1,
      cpuCoresUsed: t.cpuCoresUsed + (r.live?.cpuMillicores ?? 0) / 1000,
      cpuCoresLimit: t.cpuCoresLimit + (cpuLimitMillicores(r) ?? 0) / 1000,
      memoryGbUsed: t.memoryGbUsed + (r.live?.memoryMib ?? 0) / 1024,
      memoryGbLimit: t.memoryGbLimit + (memLimitMb(r) ?? 0) / 1024,
    }),
    { running: 0, cpuCoresUsed: 0, cpuCoresLimit: 0, memoryGbUsed: 0, memoryGbLimit: 0 },
  );
}

function liveText(t: LiveTotals): string {
  if (t.running === 0) return "live: none running";
  return `live: ${figure(t.cpuCoresUsed)} of ${figure(t.cpuCoresLimit)} cores, ${figure(t.memoryGbUsed)} of ${figure(t.memoryGbLimit)} GB in use across ${t.running} running`;
}

export interface RuntimesContext extends ModelContext {
  structuredContent: {
    workspace_ref: string;
    count: number;
    by_status: Record<string, number>;
    runtimes: { id: string; name: string; type?: string; status: string }[];
    live?: { running: number; cpu_cores_used: number; cpu_cores_limit: number; memory_gb_used: number; memory_gb_limit: number };
  };
}

/** What ui/update-model-context carries after a list load, and (with live) after a metrics poll (CAT-249). */
export function runtimesContext(workspaceRef: string, runtimes: readonly Runtime[], opts: { live?: boolean } = {}): RuntimesContext {
  const summary = summaryText(workspaceRef, runtimes);
  const t = opts.live ? liveTotals(runtimes) : null;
  const round = (n: number) => Number(figure(n));
  return {
    structuredContent: {
      workspace_ref: workspaceRef,
      count: runtimes.length,
      by_status: countByStatus(runtimes),
      runtimes: runtimes.slice(0, MAX_CONTEXT_RUNTIMES).map((r) => defined({ id: r.id, name: r.name, type: r.type, status: r.status })),
      ...(t
        ? { live: { running: t.running, cpu_cores_used: round(t.cpuCoresUsed), cpu_cores_limit: round(t.cpuCoresLimit), memory_gb_used: round(t.memoryGbUsed), memory_gb_limit: round(t.memoryGbLimit) } }
        : {}),
    },
    text: t ? `${summary.slice(0, -1)}; ${liveText(t)}.` : summary,
  };
}

/** ids in consecutive batches of at most size. */
export function batches<T>(items: readonly T[], size: number): T[][] {
  return Array.from({ length: Math.ceil(items.length / size) }, (_, i) => items.slice(i * size, (i + 1) * size));
}
