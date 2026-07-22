"use client";

import { useCallback, useState } from "react";
import { Cpu, MemoryStick, Server, HardDrive } from "lucide-react";
import { Tile, StatusDot, Sparkline } from "@catalyst/ui";
import { getCapacity, type Capacity } from "@/lib/api";
import { SessionError } from "@/lib/session";
import { usePolling } from "@/lib/use-polling";

const HISTORY = 30;

export function ClusterTiles({ onAuthError }: { onAuthError: () => void }) {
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
  // Poll every 10s, paused while the tab is hidden (was every 5s, always on).
  usePolling(load, 10000);

  if (error) return <p className="text-sm text-status-error">Cluster metrics unavailable: {error}</p>;

  const nodesHealthy = cap ? cap.nodes.ready === cap.nodes.total : false;
  return (
    <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
      <Tile
        title="CPU"
        icon={<Cpu />}
        value={cap ? `${cap.cpu.percent}%` : "—"}
        footer={cap ? `${cap.cpu.used} / ${cap.cpu.total} ${cap.cpu.unit}` : "loading…"}
      >
        <Sparkline data={cpuHist} max={100} className="w-full h-6 my-1" />
      </Tile>
      <Tile
        title="Memory"
        icon={<MemoryStick />}
        value={cap ? `${cap.memory.percent}%` : "—"}
        footer={cap ? `${cap.memory.used} / ${cap.memory.total} ${cap.memory.unit}` : "loading…"}
      >
        <Sparkline data={memHist} max={100} className="w-full h-6 my-1" />
      </Tile>
      <Tile
        title="Nodes"
        icon={<Server />}
        value={cap ? `${cap.nodes.ready}/${cap.nodes.total}` : "—"}
        footer={
          <span className="inline-flex items-center gap-1.5">
            <StatusDot status={cap ? (nodesHealthy ? "success" : "warning") : "neutral"} />
            {cap ? (nodesHealthy ? "all ready" : "degraded") : "loading…"}
          </span>
        }
      />
      <Tile
        title="Volumes"
        icon={<HardDrive />}
        value={cap ? String(cap.volumes.count) : "—"}
        footer={cap ? `${cap.volumes.provisioned_gib} GiB provisioned` : "loading…"}
      />
    </div>
  );
}
