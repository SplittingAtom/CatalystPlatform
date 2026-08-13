"use client";

import { useCallback, useState } from "react";
import { Activity, Cpu, HardDrive, MemoryStick, Server } from "lucide-react";
import { StatusDot, Sparkline } from "@catalyst/ui";
import { getCapacity, type Capacity } from "@/lib/api";
import { SessionError } from "@/lib/session";
import { usePolling } from "@/lib/use-polling";
import { RailCard, RailSection, RailStat } from "@/components/left-rail";

const HISTORY = 30;

/**
 * Compact cluster observability for the left rail (the vertical counterpart
 * to ClusterTiles). CPU/Memory carry sparklines; Nodes/Volumes are stat rows.
 */
export function ClusterRail({ onAuthError }: { onAuthError: () => void }) {
  const [cap, setCap] = useState<Capacity | null>(null);
  const [cpuHist, setCpuHist] = useState<number[]>([]);
  const [memHist, setMemHist] = useState<number[]>([]);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    getCapacity()
      .then((c) => {
        setCap(c);
        setCpuHist((h) => [...h, c.cpu.percent].slice(-HISTORY));
        setMemHist((h) => [...h, c.memory.percent].slice(-HISTORY));
      })
      .catch((e) => {
        if (e instanceof SessionError) onAuthError();
        else setError(e.message);
      });
  }, [onAuthError]);
  usePolling(load, 10000);

  const nodesHealthy = cap ? cap.nodes.ready === cap.nodes.total : false;

  return (
    <RailSection title="Cluster" icon={<Activity />}>
      {error ? (
        <p className="px-2 text-xs text-status-error">Metrics unavailable</p>
      ) : (
        <RailCard className="space-y-1">
          <UsageRow
            icon={<Cpu />} label="CPU"
            value={cap ? `${cap.cpu.percent}%` : "—"}
            sub={cap ? `${cap.cpu.used} / ${cap.cpu.total} ${cap.cpu.unit}` : "loading…"}
            hist={cpuHist}
          />
          <UsageRow
            icon={<MemoryStick />} label="Memory"
            value={cap ? `${cap.memory.percent}%` : "—"}
            sub={cap ? `${cap.memory.used} / ${cap.memory.total} ${cap.memory.unit}` : "loading…"}
            hist={memHist}
          />
          <div className="border-t my-1" />
          <RailStat
            icon={<Server />} label="Nodes"
            value={
              <span className="inline-flex items-center gap-1.5">
                <StatusDot status={cap ? (nodesHealthy ? "success" : "warning") : "neutral"} />
                {cap ? `${cap.nodes.ready}/${cap.nodes.total}` : "—"}
              </span>
            }
          />
          <RailStat
            icon={<HardDrive />} label="Volumes"
            value={cap ? String(cap.volumes.count) : "—"}
            hint={cap ? (
              <span className="ml-1 text-[11px] text-muted-foreground">{cap.volumes.provisioned_gib} GiB</span>
            ) : undefined}
          />
        </RailCard>
      )}
    </RailSection>
  );
}

function UsageRow({ icon, label, value, sub, hist }: {
  icon: React.ReactNode; label: string; value: string; sub: string; hist: number[];
}) {
  return (
    <div className="px-2 py-1.5">
      <div className="flex items-center gap-2">
        <span className="text-muted-foreground [&>svg]:h-4 [&>svg]:w-4 shrink-0">{icon}</span>
        <span className="text-sm text-muted-foreground">{label}</span>
        <span className="ml-auto text-sm font-medium tabular-nums">{value}</span>
      </div>
      <Sparkline data={hist} max={100} className="w-full h-5 mt-1" />
      <div className="text-[11px] text-muted-foreground mt-0.5">{sub}</div>
    </div>
  );
}
