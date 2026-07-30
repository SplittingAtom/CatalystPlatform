"use client";

import { useEffect, useRef, useState } from "react";
import { streamMetric } from "./metrics-stream";

/** Points kept per series — 15 minutes at the stream's ~7s tick. */
const WINDOW = 128;

export interface RuntimeTelemetry {
  /** CPU percent of the runtime's own limit, oldest → newest. */
  cpuPct: number[];
  /** Memory percent of the runtime's own limit, oldest → newest. */
  memPct: number[];
  cpuNowPct?: number;
  memNowMiB?: number;
  memLimitMb?: number;
  /** Set while the stream is failing; cleared by the next good frame. */
  error?: string;
}

const EMPTY: RuntimeTelemetry = { cpuPct: [], memPct: [] };

/** One multi-query frame from /runtimes/{id}/metrics/stream (spec 18a40ef3). */
interface TelemetryFrame {
  limits?: { cpus?: number; memory_mb?: number };
  series?: {
    runtime_cpu?: { value?: number };
    runtime_memory?: { value?: number };
  };
}

const pct = (used: number | undefined, limit: number | undefined): number =>
  used != null && limit ? Math.min((used / limit) * 100, 999) : 0;

/**
 * Live CPU/memory history for ONE runtime over one SSE connection, using the
 * comma-query form of the per-runtime metrics stream. Powers the /open top-bar
 * meters. Closes while the tab is hidden, reopens on focus; history lives in
 * a ref so re-renders never truncate it.
 */
export function useRuntimeTelemetry(id: string | null): RuntimeTelemetry {
  const [state, setState] = useState<RuntimeTelemetry>(EMPTY);
  const history = useRef<RuntimeTelemetry>(EMPTY);

  useEffect(() => {
    history.current = EMPTY;
    setState(EMPTY);
    if (!id) return;

    const onFrame = (frame: Record<string, unknown>) => {
      const { limits, series } = frame as TelemetryFrame;
      if (!series) return; // error frames and keepalives carry no series
      const cpuCores = series.runtime_cpu?.value;
      const memBytes = series.runtime_memory?.value;
      const cpuPctNow = pct(cpuCores, limits?.cpus);
      const memPctNow = pct(memBytes, (limits?.memory_mb ?? 0) * 2 ** 20);
      const prev = history.current;
      history.current = {
        cpuPct: [...prev.cpuPct, cpuPctNow].slice(-WINDOW),
        memPct: [...prev.memPct, memPctNow].slice(-WINDOW),
        cpuNowPct: cpuPctNow,
        memNowMiB: memBytes != null ? memBytes / 2 ** 20 : undefined,
        memLimitMb: limits?.memory_mb,
      };
      setState(history.current);
    };

    const onError = (message: string) =>
      setState((prev) => ({ ...prev, error: message }));

    let stop: (() => void) | null = null;
    const path = `/runtimes/${id}/metrics/stream?query=runtime_cpu,runtime_memory`;
    const open = () => { if (!stop) stop = streamMetric(path, onFrame, onError); };
    const close = () => { stop?.(); stop = null; };
    const onVisibility = () => (document.hidden ? close() : open());

    if (!document.hidden) open();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      close();
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [id]);

  return state;
}
