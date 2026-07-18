"use client";

import { useEffect, useState } from "react";
import { Cpu, MemoryStick, Server, HardDrive } from "lucide-react";
import { Tile, StatusDot } from "@catalyst/ui";
import { getCapacity, type Capacity } from "@/lib/api";
import { SessionError } from "@/lib/session";

export function ClusterTiles({ onAuthError }: { onAuthError: () => void }) {
  const [cap, setCap] = useState<Capacity | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    const load = () =>
      getCapacity()
        .then((c) => active && setCap(c))
        .catch((e) => {
          if (e instanceof SessionError) onAuthError();
          else if (active) setError(e.message);
        });
    load();
    const id = setInterval(load, 15000);
    return () => {
      active = false;
      clearInterval(id);
    };
  }, [onAuthError]);

  if (error) return <p className="text-sm text-status-error">Cluster metrics unavailable: {error}</p>;

  const nodesHealthy = cap ? cap.nodes.ready === cap.nodes.total : false;
  return (
    <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
      <Tile
        title="CPU"
        icon={<Cpu />}
        value={cap ? `${cap.cpu.percent}%` : "—"}
        footer={cap ? `${cap.cpu.used} / ${cap.cpu.total} ${cap.cpu.unit}` : "loading…"}
      />
      <Tile
        title="Memory"
        icon={<MemoryStick />}
        value={cap ? `${cap.memory.percent}%` : "—"}
        footer={cap ? `${cap.memory.used} / ${cap.memory.total} ${cap.memory.unit}` : "loading…"}
      />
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
