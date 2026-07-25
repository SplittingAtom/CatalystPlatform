"use client";

import { useEffect, useState } from "react";
import { ExternalLink, Loader2 } from "lucide-react";
import { Sparkline, StatusDot } from "@catalyst/ui";
import { getAgentRuns, getRuntimeDeploys, getRuntimeHealth, type AgentRun } from "@/lib/api";
import { ageFrom } from "@/lib/age";
import { appUrl, type Workload } from "@/lib/workload";
import type { WorkloadMetricsSample } from "@/lib/project-metrics";

/**
 * The tile's body band — the ONLY type-aware region of the frame
 * (spec e9523fa8 D10).
 *
 * Two rules hold everywhere in this file:
 *   1. When nothing is live, state text replaces the band. A tile never shows
 *      an empty chart.
 *   2. Sparklines render only once they have points; until then the number
 *      stands on its own.
 */
export function WorkloadBand({ workload, metrics, pauseMaxMinutes = 0, onLogs }: {
  workload: Workload; metrics: WorkloadMetricsSample;
  /** 0 = no auto-hibernate deadline. */
  pauseMaxMinutes?: number;
  onLogs: () => void;
}) {
  if (workload.state !== "running") {
    return <StateBand workload={workload} pauseMaxMinutes={pauseMaxMinutes} onLogs={onLogs} />;
  }
  if (workload.type === "application") return <ApplicationBand workload={workload} />;
  if (workload.type === "agent") return <AgentBand workload={workload} />;
  return <DevelopmentBand workload={workload} metrics={metrics} />;
}

// ── live bands ──────────────────────────────────────────────────────────────

function DevelopmentBand({ workload, metrics }:
  { workload: Workload; metrics: WorkloadMetricsSample }) {
  const limitGib = workload.memoryMb != null ? workload.memoryMb / 1024 : null;
  const usedGib = metrics.memNowMiB != null ? metrics.memNowMiB / 1024 : null;
  return (
    <div className="space-y-1.5">
      <MeterRow label="CPU"
        value={metrics.cpuNowPct != null ? `${Math.round(metrics.cpuNowPct)}%` : "—"}
        data={metrics.cpuPct} />
      <MeterRow label="MEM"
        value={usedGib != null && limitGib != null
          ? `${usedGib.toFixed(1)} / ${Math.round(limitGib)} GiB`
          : limitGib != null ? `— / ${Math.round(limitGib)} GiB` : "—"}
        data={metrics.memPct} />
    </div>
  );
}

function MeterRow({ label, value, data }: { label: string; value: string; data: number[] }) {
  return (
    <div className="flex items-center gap-2 text-xs">
      <span className="w-8 text-muted-foreground">{label}</span>
      <span className="w-28 tabular-nums">{value}</span>
      {data.length > 0 && <Sparkline data={data} max={100} width={90} height={18} />}
    </div>
  );
}

function ApplicationBand({ workload }: { workload: Workload }) {
  const [health, setHealth] = useState<{ health: string; ready: boolean } | null>(null);
  const [ref, setRef] = useState<string | null>(null);
  const url = appUrl(workload);

  useEffect(() => {
    let live = true;
    getRuntimeHealth(workload.id)
      .then((h) => { if (live) setHealth({ health: h.health, ready: h.ready }); })
      .catch(() => { /* health is advisory here; the Manage dialog has detail */ });
    getRuntimeDeploys(workload.id)
      .then((d) => { if (live) setRef(d.deploys[0]?.sha?.slice(0, 7) ?? null); })
      .catch(() => { /* never deployed */ });
    return () => { live = false; };
  }, [workload.id]);

  return (
    <div className="space-y-1.5 text-xs">
      <div className="flex items-center gap-2">
        {health ? (
          <span className="flex items-center gap-1">
            <StatusDot status={health.ready ? "success" : "warning"} />
            {health.health}
          </span>
        ) : (
          <span className="text-muted-foreground">health —</span>
        )}
        {workload.accessTier && (
          <span className="rounded-full border px-1.5 text-muted-foreground" title="Access tier">
            {workload.accessTier}
          </span>
        )}
        {ref && <span className="font-mono text-muted-foreground" title="Deployed commit">{ref}</span>}
      </div>
      {url && (
        <a href={url} target="_blank" rel="noreferrer"
          className="flex items-center gap-1 text-primary hover:underline font-mono truncate">
          {workload.subdomain}.app.foundry… <ExternalLink className="h-3 w-3 shrink-0" />
        </a>
      )}
    </div>
  );
}

function AgentBand({ workload }: { workload: Workload }) {
  const [data, setData] = useState<{
    runs: AgentRun[]; month_tokens: number; token_quota_monthly: number | null;
  } | null>(null);

  useEffect(() => {
    let live = true;
    getAgentRuns(workload.id)
      .then((d) => { if (live) setData(d); })
      .catch(() => { /* never invoked */ });
    return () => { live = false; };
  }, [workload.id]);

  if (!data) return <p className="text-xs text-muted-foreground">No runs yet.</p>;

  const dayAgo = Date.now() - 24 * 3600 * 1000;
  const today = data.runs.filter((r) => r.started_at && Date.parse(r.started_at) > dayAgo).length;
  const active = data.runs.filter((r) => r.status === "running" || r.status === "queued").length;
  const last = data.runs[0];
  const quota = data.token_quota_monthly;

  return (
    <div className="space-y-1 text-xs">
      <div className="flex items-center gap-3">
        <span>{today} run{today === 1 ? "" : "s"} today</span>
        {active > 0 && <span className="text-primary">{active} active</span>}
      </div>
      <div className="text-muted-foreground">
        {data.month_tokens.toLocaleString()} tokens this month
        {quota ? ` of ${quota.toLocaleString()}` : ""}
      </div>
      {last && (
        <div className="flex items-center gap-1 text-muted-foreground">
          <StatusDot status={last.status === "succeeded" ? "success"
            : last.status === "failed" ? "error" : "warning"} />
          last run {last.status}
        </div>
      )}
    </div>
  );
}

// ── state bands (replace the body when nothing is live) ─────────────────────

function StateBand({ workload, pauseMaxMinutes, onLogs }:
  { workload: Workload; pauseMaxMinutes: number; onLogs: () => void }) {
  const since = workload.createdAt ? ageFrom(workload.createdAt) : null;
  const diskGb = workload.storageGb;

  switch (workload.state) {
    case "provisioning":
    case "starting":
      return (
        <div className="flex items-start gap-2 text-xs text-muted-foreground">
          <Loader2 className="h-3.5 w-3.5 mt-0.5 shrink-0 text-primary animate-spin" />
          <span>
            {workload.state === "provisioning"
              ? "Pulling the image and creating the volume…"
              : "Cloning the repo and starting the container…"}
            {workload.statusMessage && (
              <span className="block">{workload.statusMessage}</span>
            )}
          </span>
        </div>
      );

    case "paused":
      return <PausedBand workload={workload} pauseMaxMinutes={pauseMaxMinutes} />;

    case "hibernated":
      return (
        <p className="text-xs text-muted-foreground">
          Auto-hibernated{diskGb ? ` · ${diskGb} GiB on disk kept` : " · disk kept"} · starts in ~20s
        </p>
      );

    case "stopping":
      return <p className="text-xs text-muted-foreground">Shutting down…</p>;

    case "stopped":
      return (
        <p className="text-xs text-muted-foreground">
          Stopped by you{diskGb ? ` · ${diskGb} GiB on disk kept` : " · disk kept"}
        </p>
      );

    case "error":
      return <ErrorBand workload={workload} onLogs={onLogs} />;

    default:
      return null;
  }
}

/** Plain-language reason, restart count, and the way to the actual output. */
function ErrorBand({ workload, onLogs }: { workload: Workload; onLogs: () => void }) {
  const [restarts, setRestarts] = useState<number | null>(null);

  useEffect(() => {
    let live = true;
    getRuntimeHealth(workload.id)
      .then((h) => { if (live) setRestarts(h.restart_count); })
      .catch(() => { /* the pod may be gone entirely */ });
    return () => { live = false; };
  }, [workload.id]);

  return (
    <div className="space-y-1 text-xs">
      <p className="text-status-error">
        {workload.statusMessage || "The container could not start."}
      </p>
      {restarts != null && restarts > 0 && (
        <p className="text-muted-foreground">restarted {restarts}x</p>
      )}
      <button onClick={onLogs} className="text-primary hover:underline">View logs</button>
    </div>
  );
}

/**
 * Paused is the one state that costs something invisible: the pod keeps its
 * memory. The band says so in GiB, and shows how long before the platform
 * hibernates it anyway (spec e9523fa8 D12).
 */
function PausedBand({ workload, pauseMaxMinutes }:
  { workload: Workload; pauseMaxMinutes: number }) {
  const heldGib = workload.memoryMb ? Math.round(workload.memoryMb / 1024) : null;
  // The server records a partial freeze in status_message when pid 1 survived.
  const partial = (workload.statusMessage ?? "").startsWith("Partially paused");
  const pausedFor = workload.pausedAt ? ageFrom(workload.pausedAt) : null;
  const remaining = (() => {
    if (!pauseMaxMinutes || !workload.pausedAt) return null;
    const elapsedMin = (Date.now() - Date.parse(workload.pausedAt)) / 60000;
    const left = Math.max(0, Math.round(pauseMaxMinutes - elapsedMin));
    return left;
  })();

  return (
    <div className="text-xs text-muted-foreground space-y-0.5">
      <p>
        Paused{pausedFor ? ` ${pausedFor} ago` : ""}
        {heldGib != null ? ` · ${heldGib} GiB held in memory` : ""} · resumes instantly
      </p>
      {partial && (
        <p className="text-status-warning">
          Partial: this Container&apos;s server runs as PID 1 and keeps running.
        </p>
      )}
      {remaining != null && (
        <p>
          {remaining > 0
            ? `Auto-hibernates in ~${remaining} min`
            : "Auto-hibernating now"}
        </p>
      )}
    </div>
  );
}
