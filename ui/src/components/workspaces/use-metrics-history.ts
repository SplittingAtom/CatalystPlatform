"use client";

import { useEffect, useRef, useState } from "react";
import {
  getWorkspaceRuntimeMetrics,
  type WorkspaceRuntimeMetric,
} from "@/lib/api/compute";

// Rolling window of metric samples per workspace. The dashboard panels at
// the top of the page already pull cluster-wide history from Prometheus;
// here we just accumulate per-workspace samples client-side from the
// existing poll so we can draw little inline sparklines without a second
// Prometheus round-trip per workspace.
const MAX_POINTS = 60;
const FAST_POLL_MS = 5_000;
const DISK_POLL_EVERY_N = 6; // ~every 30s, since df-exec is expensive

export interface MetricSeries {
  cpuMillicores: number[];
  memoryMib: number[];
  latest: WorkspaceRuntimeMetric | null;
}

function pushBounded(buf: number[], v: number): number[] {
  const next = buf.length >= MAX_POINTS ? buf.slice(buf.length - MAX_POINTS + 1) : buf.slice();
  next.push(v);
  return next;
}

export function useWorkspaceMetricsHistory(
  runningWorkspaceIds: string[],
): Record<string, MetricSeries> {
  const [series, setSeries] = useState<Record<string, MetricSeries>>({});
  const tickRef = useRef(0);
  // Stable dependency key so the effect doesn't re-subscribe when the order
  // of ids changes but the set doesn't.
  const idKey = [...runningWorkspaceIds].sort().join(",");

  useEffect(() => {
    let cancelled = false;

    async function poll() {
      const includeDisk = tickRef.current % DISK_POLL_EVERY_N === 0;
      tickRef.current += 1;
      const r = await getWorkspaceRuntimeMetrics(includeDisk);
      if (cancelled || !r.data) return;
      setSeries((prev) => {
        const next: Record<string, MetricSeries> = {};
        for (const m of r.data!.workspaces) {
          const existing = prev[m.workspace_id] ?? {
            cpuMillicores: [],
            memoryMib: [],
            latest: null,
          };
          next[m.workspace_id] = {
            cpuMillicores: pushBounded(
              existing.cpuMillicores,
              m.cpu_millicores ?? 0,
            ),
            memoryMib: pushBounded(existing.memoryMib, m.memory_mib ?? 0),
            // Preserve the last disk measurement when the current sample
            // skipped the (expensive) df call.
            latest: {
              ...m,
              disk_used_mib: m.disk_used_mib ?? existing.latest?.disk_used_mib ?? null,
              disk_total_mib:
                m.disk_total_mib ?? existing.latest?.disk_total_mib ?? null,
            },
          };
        }
        return next;
      });
    }

    poll();
    const interval = setInterval(poll, FAST_POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(interval);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [idKey]);

  return series;
}
