"use client";

import { useEffect, useRef, useState } from "react";
import { streamMetric } from "@/lib/metrics-stream";

/** Points kept per series — 15 minutes at the stream's ~7s tick. */
const WINDOW = 128;

/** What one tile's body band draws. */
export interface WorkloadMetricsSample {
  /** CPU percent of the workload's own limit, oldest → newest. */
  cpuPct: number[];
  /** Memory percent of the workload's own limit, oldest → newest. */
  memPct: number[];
  cpuNowPct?: number;
  memNowMiB?: number;
}

export type ProjectMetrics = Record<string, WorkloadMetricsSample>;

const EMPTY: WorkloadMetricsSample = { cpuPct: [], memPct: [] };

export const sampleFor = (m: ProjectMetrics, id: string): WorkloadMetricsSample => m[id] ?? EMPTY;

export interface ProjectMetricsState {
  metrics: ProjectMetrics;
  /** Live status per workload id — lets tiles and tab badges move without a
   *  list refetch. Empty until the first frame arrives. */
  statuses: Record<string, string>;
}

/** One workload's slice of a stream frame. */
interface Frame {
  workloads?: Record<string, {
    status?: string | null;
    cpu_cores?: number;
    cpu_limit?: number;
    memory_bytes?: number;
    memory_limit_bytes?: number;
  }>;
}

const pct = (used: number | undefined, limit: number | undefined): number =>
  used != null && limit ? Math.min((used / limit) * 100, 999) : 0;

/**
 * Live CPU/memory series and statuses for every Workload in a project, over
 * exactly ONE SSE connection (spec e9523fa8 D13).
 *
 * Before this, each tile opened `/runtimes/{id}/metrics/stream`, so a project
 * with nine Workloads held nine connections — and the tile grid makes that the
 * norm rather than the exception. The per-runtime stream stays for the metrics
 * dialog, which needs a single named query at a chosen window.
 *
 * The connection closes when the tab is hidden and reopens on focus; history
 * accumulates in a ref so re-renders never truncate it.
 */
export function useProjectMetrics(owner: string, repo: string, ids: string[]): ProjectMetricsState {
  const [state, setState] = useState<ProjectMetricsState>({ metrics: {}, statuses: {} });
  const history = useRef<ProjectMetrics>({});
  const key = ids.join(",");

  useEffect(() => {
    if (!key) {
      history.current = {};
      setState({ metrics: {}, statuses: {} });
      return;
    }

    const onFrame = (frame: Record<string, unknown>) => {
      const rows = (frame as Frame).workloads;
      if (!rows) return;
      const statuses: Record<string, string> = {};
      for (const [id, row] of Object.entries(rows)) {
        if (row.status) statuses[id] = row.status;
        const cpuPct = pct(row.cpu_cores, row.cpu_limit);
        const memPct = pct(row.memory_bytes, row.memory_limit_bytes);
        const prev = history.current[id] ?? EMPTY;
        history.current[id] = {
          cpuPct: [...prev.cpuPct, cpuPct].slice(-WINDOW),
          memPct: [...prev.memPct, memPct].slice(-WINDOW),
          cpuNowPct: cpuPct,
          memNowMiB: row.memory_bytes != null ? row.memory_bytes / 2 ** 20 : undefined,
        };
      }
      setState({ metrics: { ...history.current }, statuses });
    };

    let stop: (() => void) | null = null;
    const path = `/projects/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}/runtimes/stream`;
    const open = () => { if (!stop) stop = streamMetric(path, onFrame); };
    const close = () => { stop?.(); stop = null; };
    const onVisibility = () => (document.hidden ? close() : open());

    if (!document.hidden) open();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      close();
      document.removeEventListener("visibilitychange", onVisibility);
    };
    // `key` (not `ids`) so a re-render with an equal array does not reconnect.
  }, [owner, repo, key]);

  return state;
}
