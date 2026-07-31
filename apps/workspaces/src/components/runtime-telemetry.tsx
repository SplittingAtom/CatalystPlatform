"use client";

import { Sparkline } from "@catalyst/ui";
import { useRuntimeTelemetry } from "@/lib/use-runtime-telemetry";

/**
 * Compact live CPU/RAM meters for the /open top bar (spec 18a40ef3): a rolling
 * sparkline with the current value beside it, fed by one SSE connection. On
 * narrow screens the sparklines drop and only the value chips remain. Renders
 * nothing fatal on stream trouble — the git bar must never break.
 */
export function RuntimeTelemetry({ runtimeId }: { runtimeId: string }) {
  const t = useRuntimeTelemetry(runtimeId);

  const memNow = t.memNowMiB != null
    ? t.memNowMiB >= 1024
      ? `${(t.memNowMiB / 1024).toFixed(1)} GiB`
      : `${Math.round(t.memNowMiB)} MiB`
    : "—";
  const cpuNow = t.cpuNowPct != null ? `${Math.round(t.cpuNowPct)}%` : "—";
  const memTitle = t.memLimitMb
    ? `Memory — ${memNow} of ${Math.round(t.memLimitMb / 1024)} GiB limit`
    : "Memory";
  const cpuTitle = t.cpuNowPct != null
    ? `CPU — ${t.cpuNowPct.toFixed(1)}% of limit`
    : "CPU";

  return (
    <span className="hidden sm:flex items-center gap-3 text-xs shrink-0"
      data-testid="runtime-telemetry">
      <span className="flex items-center gap-1.5" title={cpuTitle}>
        <span className="text-muted-foreground">CPU</span>
        <span className="tabular-nums w-9 text-right">{cpuNow}</span>
        <span className="hidden md:inline-flex">
          <Sparkline data={t.cpuPct} max={100} width={72} height={16} />
        </span>
      </span>
      <span className="flex items-center gap-1.5" title={memTitle}>
        <span className="text-muted-foreground">MEM</span>
        <span className="tabular-nums w-14 text-right">{memNow}</span>
        <span className="hidden md:inline-flex">
          <Sparkline data={t.memPct} max={100} width={72} height={16} />
        </span>
      </span>
    </span>
  );
}
