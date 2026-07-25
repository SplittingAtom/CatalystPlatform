"use client";

import { useCallback, useRef, useState } from "react";
import { usePolling } from "@/lib/use-polling";
import { getWorkloadMetrics } from "@/lib/api";

/** Points kept per series — 15 minutes at the stream's tick resolution. */
const WINDOW = 90;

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

/**
 * Live CPU/memory series for every running Workload in a project.
 *
 * The history accumulates in a ref so a re-render never truncates it, and
 * `usePolling` stops the whole thing while the tab is hidden.
 *
 * This is the seam the multiplexed project SSE (P1a.6) replaces: tiles read
 * `ProjectMetrics` and do not know where the numbers come from.
 */
export function useProjectMetrics(owner: string, repo: string, ids: string[]): ProjectMetrics {
  const [metrics, setMetrics] = useState<ProjectMetrics>({});
  const history = useRef<ProjectMetrics>({});
  const key = ids.join(",");

  const poll = useCallback(() => {
    if (!key) return;
    const targets = key.split(",");
    Promise.all(targets.map((id) =>
      getWorkloadMetrics(owner, repo, id)
        .then((m) => {
          const cpuPct = m.cpus ? (m.cpu_millicores / (m.cpus * 1000)) * 100 : m.cpu_millicores;
          const memPct = m.memory_mb ? (m.memory_mib / m.memory_mb) * 100 : m.memory_mib;
          const prev = history.current[id] ?? EMPTY;
          history.current[id] = {
            cpuPct: [...prev.cpuPct, cpuPct].slice(-WINDOW),
            memPct: [...prev.memPct, memPct].slice(-WINDOW),
            cpuNowPct: cpuPct,
            memNowMiB: m.memory_mib,
          };
        })
        .catch(() => { /* one workload's blip must not blank the others */ })))
      .then(() => setMetrics({ ...history.current }));
  }, [owner, repo, key]);

  usePolling(poll, 10000, key.length > 0);
  return metrics;
}
