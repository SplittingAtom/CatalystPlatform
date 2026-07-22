"use client";

import { useEffect, useRef, useState } from "react";
import { X, Cpu, MemoryStick, Network, HardDrive, Activity, Timer, AlertTriangle } from "lucide-react";
import { Sparkline } from "@catalyst/ui";
import { getRuntimeSeries, type AgentMetricQuery, type AppMetricQuery, type Instance, type MetricQuery, type MetricWindow } from "@/lib/api";
import { streamMetric } from "@/lib/metrics-stream";

const WINDOWS: MetricWindow[] = ["1h", "24h", "7d"];
const BUF = 120;

type MetricDef = { q: MetricQuery | AppMetricQuery | AgentMetricQuery; label: string; icon: typeof Cpu; fmt: (v: number) => string };

const RUNTIME_METRICS: MetricDef[] = [
  { q: "runtime_cpu", label: "CPU", icon: Cpu, fmt: (v) => `${v.toFixed(2)} cores` },
  { q: "runtime_memory", label: "Memory", icon: MemoryStick, fmt: (v) => `${(v / 2 ** 20).toFixed(0)} MiB` },
  { q: "runtime_network", label: "Network", icon: Network, fmt: (v) => `${(v / 1024).toFixed(1)} KiB/s` },
  { q: "runtime_pv_usage", label: "Volume", icon: HardDrive, fmt: (v) => `${(v / 2 ** 30).toFixed(2)} GiB` },
];
const APP_METRICS: MetricDef[] = [
  { q: "app_request_rate", label: "Requests", icon: Activity, fmt: (v) => `${v.toFixed(2)} req/s` },
  { q: "app_latency", label: "p95 latency", icon: Timer, fmt: (v) => `${(v * 1000).toFixed(0)} ms` },
  { q: "app_error_rate", label: "Error rate", icon: AlertTriangle, fmt: (v) => `${(v * 100).toFixed(1)} %` },
];
const AGENT_METRICS: MetricDef[] = [
  { q: "agent_invocations", label: "Invocations", icon: Activity, fmt: (v) => `${v.toFixed(3)} /s` },
  { q: "agent_run_duration", label: "p95 run", icon: Timer, fmt: (v) => `${(v * 1000).toFixed(0)} ms` },
  { q: "agent_queue_depth", label: "In-flight", icon: AlertTriangle, fmt: (v) => `${v.toFixed(0)}` },
];

/** Live per-Runtime metrics: CPU / memory / network / volume sparklines over a
 * selectable window, seeded from history and appended live via the proxy SSE.
 * The browser only ever calls /bff — never Prometheus. */
export function RuntimeMetricsModal({ instance, onClose }:
  { instance: Instance; onClose: () => void }) {
  const [window, setWindow] = useState<MetricWindow>("1h");
  const [data, setData] = useState<Record<string, number[]>>({});
  const [last, setLast] = useState<Record<string, number>>({});
  const dataRef = useRef(data);
  dataRef.current = data;

  // Apps/agents get their extra charts in addition to the resource sparklines.
  const METRICS = instance.type === "application"
    ? [...RUNTIME_METRICS, ...APP_METRICS]
    : instance.type === "agent"
      ? [...RUNTIME_METRICS, ...AGENT_METRICS]
      : RUNTIME_METRICS;

  // Seed history when the window changes.
  useEffect(() => {
    let active = true;
    Promise.all(METRICS.map((m) => getRuntimeSeries(instance.id, m.q, window).catch(() => null)))
      .then((results) => {
        if (!active) return;
        const seeded: Record<string, number[]> = {};
        const lasts: Record<string, number> = {};
        results.forEach((r, i) => {
          const vals = (r?.series ?? []).map(([, v]) => v).slice(-BUF);
          seeded[METRICS[i].q] = vals;
          if (vals.length) lasts[METRICS[i].q] = vals[vals.length - 1];
        });
        setData(seeded);
        setLast(lasts);
      });
    return () => { active = false; };
  }, [instance.id, window]);

  // Live append via one SSE stream per metric.
  useEffect(() => {
    const stops = METRICS.map((m) =>
      streamMetric(`/runtimes/${instance.id}/metrics/stream?query=${m.q}&window=${window}`, (frame) => {
        const v = Number((frame as { value?: number }).value ?? 0);
        setLast((l) => ({ ...l, [m.q]: v }));
        setData((d) => ({ ...d, [m.q]: [...(d[m.q] ?? []), v].slice(-BUF) }));
      }),
    );
    return () => stops.forEach((stop) => stop());
  }, [instance.id, window]);

  return (
    <div className="fixed inset-0 z-50 bg-black/50 flex items-center justify-center p-4">
      <div className="bg-card border rounded-lg w-full max-w-2xl">
        <div className="flex items-center gap-2 p-3 border-b">
          <span className="font-semibold">Metrics — {instance.name}</span>
          <div className="ml-auto flex items-center gap-1">
            {WINDOWS.map((w) => (
              <button key={w} onClick={() => setWindow(w)}
                aria-pressed={window === w}
                className={"rounded px-2 py-0.5 text-xs border " +
                  (window === w ? "border-primary bg-primary/10" : "hover:bg-secondary")}>
                {w}
              </button>
            ))}
            <button onClick={onClose} className="p-1 rounded hover:bg-secondary ml-1"><X className="h-4 w-4" /></button>
          </div>
        </div>
        <div className="p-4 grid grid-cols-1 sm:grid-cols-2 gap-4">
          {METRICS.map(({ q, label, icon: Icon, fmt }) => {
            const vals = data[q] ?? [];
            const cur = last[q];
            return (
              <div key={q} className="rounded-md border p-3">
                <div className="flex items-center gap-2 text-sm">
                  <Icon className="h-4 w-4 text-primary" />
                  <span className="font-medium">{label}</span>
                  <span className="ml-auto text-xs text-muted-foreground">
                    {cur === undefined ? "—" : fmt(cur)}
                  </span>
                </div>
                <Sparkline data={vals} className="w-full h-10 mt-2" />
                {vals.length === 0 && (
                  <p className="text-xs text-muted-foreground mt-1">no data yet</p>
                )}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
