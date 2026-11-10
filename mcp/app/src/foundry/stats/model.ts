// Pure model of Foundry Cluster Stats (CAT-248): the guard for
// open_cluster_stats' untrusted structuredContent (get_capacity's shape) and
// the model context the app publishes. No DOM, no bridge: unit-testable.
import type { ModelContext } from "../../model";

export const STATS_TOOL = "open_cluster_stats";
/** Auto refresh period while the toggle is on and the app is visible (CAT-248). */
export const AUTO_REFRESH_MS = 15_000;
/** A gauge turns amber, then red, at these percentages. */
export const WARN_PERCENT = 75;
export const DANGER_PERCENT = 90;

const UNIT = /^[A-Za-z]{1,16}$/;

export interface Gauge {
  used?: number;
  total?: number;
  unit?: string;
  /** Always within 0..100. */
  percent?: number;
}

export interface Capacity {
  metricsAvailable: boolean;
  nodes: { ready?: number; total?: number };
  cpu: Gauge;
  memory: Gauge;
  volumes: { count?: number; provisionedGib?: number };
}

function isObject(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function amount(v: unknown): number | undefined {
  return typeof v === "number" && Number.isFinite(v) && v >= 0 ? v : undefined;
}

function count(v: unknown): number | undefined {
  return Number.isInteger(v) && (v as number) >= 0 ? (v as number) : undefined;
}

/** Drops undefined values so the projection only carries what was reported. */
function defined<T extends Record<string, unknown>>(o: T): T {
  return Object.fromEntries(Object.entries(o).filter(([, v]) => v !== undefined)) as T;
}

function gaugeOf(v: unknown): Gauge {
  if (!isObject(v)) return {};
  const p = typeof v.percent === "number" && Number.isFinite(v.percent) ? Math.min(100, Math.max(0, v.percent)) : undefined;
  return defined({
    used: amount(v.used),
    total: amount(v.total),
    unit: typeof v.unit === "string" && UNIT.test(v.unit) ? v.unit : undefined,
    percent: p,
  });
}

/** get_capacity's result as the tiles consume it; never throws on hostile input. */
export function capacityOf(structured: unknown): Capacity {
  const s = isObject(structured) ? structured : {};
  const nodes = isObject(s.nodes) ? s.nodes : {};
  const volumes = isObject(s.volumes) ? s.volumes : {};
  return {
    metricsAvailable: s.metrics_available === true,
    nodes: defined({ ready: count(nodes.ready), total: count(nodes.total) }),
    cpu: gaugeOf(s.cpu),
    memory: gaugeOf(s.memory),
    volumes: defined({ count: count(volumes.count), provisionedGib: amount(volumes.provisioned_gib) }),
  };
}

/** One decimal at most: 12.34 -> "12.3", 41.0 -> "41". */
export function figure(n: number): string {
  return String(Math.round(n * 10) / 10);
}

/** "" below WARN_PERCENT, then "warn", then "danger". */
export function levelOf(percent: number): "" | "warn" | "danger" {
  if (percent >= DANGER_PERCENT) return "danger";
  if (percent >= WARN_PERCENT) return "warn";
  return "";
}

/** Local wall-clock time, HH:MM:SS. */
export function clockTime(d: Date): string {
  return [d.getHours(), d.getMinutes(), d.getSeconds()].map((n) => String(n).padStart(2, "0")).join(":");
}

function nodesText(n: Capacity["nodes"]): string | null {
  if (n.ready !== undefined && n.total !== undefined) return `${n.ready} of ${n.total} nodes ready`;
  if (n.total !== undefined) return `${n.total} nodes`;
  if (n.ready !== undefined) return `${n.ready} nodes ready`;
  return null;
}

function gaugeText(label: string, g: Gauge): string | null {
  const unit = g.unit ? ` ${g.unit}` : "";
  const pct = g.percent !== undefined ? `${Math.round(g.percent)}%` : null;
  let body: string | null = null;
  if (g.used !== undefined && g.total !== undefined) body = `${figure(g.used)} of ${figure(g.total)}${unit}`;
  else if (g.used !== undefined) body = `${figure(g.used)}${unit} used`;
  else if (g.total !== undefined) body = `${figure(g.total)}${unit} total`;
  if (body && pct) return `${label} ${body} (${pct})`;
  if (body) return `${label} ${body}`;
  return pct ? `${label} ${pct}` : null;
}

function volumesText(v: Capacity["volumes"]): string | null {
  const gib = v.provisionedGib !== undefined ? `${figure(v.provisionedGib)} GiB provisioned` : null;
  if (v.count !== undefined) return `${v.count} volumes${gib ? ` (${gib})` : ""}`;
  return gib;
}

/** The one-line summary the model reads (CAT-248). */
export function capacityText(c: Capacity): string {
  if (!c.metricsAvailable) return "Foundry cluster: capacity data is unavailable (compute reported no nodes; its metrics source is probably down).";
  const parts = [nodesText(c.nodes), gaugeText("CPU", c.cpu), gaugeText("memory", c.memory), volumesText(c.volumes)].filter((p): p is string => p !== null);
  return parts.length > 0 ? `Foundry cluster: ${parts.join(", ")}.` : "Foundry cluster: no capacity figures were reported.";
}

export interface StatsContext extends ModelContext {
  structuredContent: {
    nodes: { ready?: number; total?: number };
    cpu: Gauge;
    memory: Gauge;
    volumes: { count?: number; provisioned_gib?: number };
    metrics_available: boolean;
    updated_at: string;
  };
}

/** What ui/update-model-context carries after every successful load (CAT-248). */
export function statsContext(c: Capacity, updatedAt: Date): StatsContext {
  return {
    structuredContent: {
      nodes: { ...c.nodes },
      cpu: { ...c.cpu },
      memory: { ...c.memory },
      volumes: defined({ count: c.volumes.count, provisioned_gib: c.volumes.provisionedGib }),
      metrics_available: c.metricsAvailable,
      updated_at: updatedAt.toISOString(),
    },
    text: capacityText(c),
  };
}
