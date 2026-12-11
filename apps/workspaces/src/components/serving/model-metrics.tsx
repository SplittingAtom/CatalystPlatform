"use client";

/**
 * Model page live metrics (spec fb278c86 D21): the three named queries
 * (request rate, p95 latency, error rate) streamed over ONE SSE connection
 * through the D18 proxy — the browser never reaches Prometheus.
 */

import { useEffect, useRef, useState } from "react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle, Sparkline } from "@catalyst/ui";
import { streamSse } from "@/lib/metrics-stream";

const QUERIES = "model_request_rate,model_latency,model_error_rate";
const POINTS = 96;

type Frame = {
  t: number;
  series: Record<string, { value: number; unit: string }>;
};

type Buffers = Record<string, number[]>;

const METRIC_META: Array<{ key: string; label: string; format: (v: number) => string }> = [
  { key: "model_request_rate", label: "Requests", format: (v) => `${v.toFixed(2)} req/s` },
  { key: "model_latency", label: "p95 latency", format: (v) => `${(v * 1000).toFixed(0)} ms` },
  { key: "model_error_rate", label: "Errors", format: (v) => `${v.toFixed(2)} req/s` },
];

export function ModelMetrics({ owner, repo, slug }: {
  owner: string; repo: string; slug: string;
}) {
  const buffers = useRef<Buffers>({});
  const [latest, setLatest] = useState<Frame | null>(null);
  const [denied, setDenied] = useState(false);

  useEffect(() => {
    const stop = streamSse(
      `/metrics/models/${owner}/${repo}/${slug}/stream?query=${QUERIES}`,
      {
        onEvent: (_event, data) => {
          try {
            const frame = data as unknown as Frame;
            if (!frame.series) return;
            for (const [key, entry] of Object.entries(frame.series)) {
              const buf = buffers.current[key] ?? [];
              buffers.current[key] = [...buf.slice(-(POINTS - 1)), entry.value];
            }
            setLatest(frame);
          } catch {
            /* malformed frame — skip */
          }
        },
        onError: (message) => {
          if (message.includes("403")) setDenied(true);
        },
      },
    );
    return stop;
  }, [owner, repo, slug]);

  if (denied) return null;

  return (
    <Card>
      <CardHeader>
        <CardTitle as="h2">Live metrics</CardTitle>
        <CardDescription>via the platform metrics proxy</CardDescription>
      </CardHeader>
      <CardContent>
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
          {METRIC_META.map(({ key, label, format }) => {
            const buf = buffers.current[key] ?? [];
            const value = latest?.series?.[key]?.value ?? 0;
            return (
              <div key={key} className="rounded border p-3">
                <div className="flex items-baseline justify-between mb-1">
                  <span className="text-xs text-muted-foreground">{label}</span>
                  <span className="text-sm font-mono">{format(value)}</span>
                </div>
                <Sparkline data={buf.length ? buf : [0, 0]} width={220} height={28} />
              </div>
            );
          })}
        </div>
      </CardContent>
    </Card>
  );
}
