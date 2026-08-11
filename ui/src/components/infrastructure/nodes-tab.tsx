"use client";

import { useCallback, useEffect, useState } from "react";
import {
  CheckCircle2,
  Cpu,
  HardDrive,
  Loader2,
  RefreshCw,
  Server,
  XCircle,
} from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { getNodesStorage, listK8sNodes } from "@/lib/api/infrastructure";
import type { K8sNode, NodeDrive } from "@/types/infrastructure";
import { formatAge, formatQuantity } from "./k8s-format";

function formatBytes(bytes: number): string {
  if (bytes >= 2 ** 40) return `${(bytes / 2 ** 40).toFixed(1)} TiB`;
  if (bytes >= 2 ** 30) return `${(bytes / 2 ** 30).toFixed(1)} GiB`;
  if (bytes >= 2 ** 20) return `${(bytes / 2 ** 20).toFixed(1)} MiB`;
  return `${Math.round(bytes / 1024)} KiB`;
}

export function NodesTab() {
  const [nodes, setNodes] = useState<K8sNode[]>([]);
  const [storage, setStorage] = useState<Record<string, NodeDrive[]> | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    const [result, storageResult] = await Promise.all([
      listK8sNodes(),
      getNodesStorage(),
    ]);
    if (result.data) {
      setNodes(result.data.nodes);
      setError(null);
    } else {
      setError(result.error || "Failed to load nodes");
    }
    // Storage degrades gracefully — the section simply hides when
    // Prometheus/node-exporter is unreachable.
    setStorage(storageResult.data?.available ? storageResult.data.nodes : null);
    setLoading(false);
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  if (loading) {
    return (
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {[1, 2, 3, 4].map((i) => (
          <Card key={i}>
            <CardHeader className="pb-2">
              <Skeleton className="h-5 w-48" />
              <Skeleton className="h-4 w-24" />
            </CardHeader>
            <CardContent>
              <Skeleton className="h-20 w-full" />
            </CardContent>
          </Card>
        ))}
      </div>
    );
  }

  if (error) {
    return (
      <Card>
        <CardContent className="py-8 text-center space-y-4">
          <XCircle className="h-12 w-12 mx-auto text-destructive" />
          <div>
            <h3 className="font-medium">Failed to load nodes</h3>
            <p className="text-sm text-muted-foreground">{error}</p>
          </div>
          <Button onClick={load} variant="outline">
            <RefreshCw className="h-4 w-4 mr-2" />
            Retry
          </Button>
        </CardContent>
      </Card>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div className="text-sm text-muted-foreground">
          {nodes.length} {nodes.length === 1 ? "node" : "nodes"}
        </div>
        <Button variant="outline" size="sm" onClick={load}>
          <RefreshCw className="h-4 w-4 mr-2" />
          Refresh
        </Button>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {nodes.map((n) => (
          <Card key={n.name}>
            <CardHeader className="pb-2">
              <div className="flex items-center justify-between">
                <CardTitle className="text-base flex items-center gap-2">
                  <Server className="h-5 w-5" />
                  {n.name}
                </CardTitle>
                {n.status === "Ready" ? (
                  <Badge variant="default" className="gap-1">
                    <CheckCircle2 className="h-3 w-3" />
                    Ready
                  </Badge>
                ) : (
                  <Badge variant="destructive">{n.status}</Badge>
                )}
              </div>
              <CardDescription className="flex items-center gap-3">
                <span>
                  {n.roles.map((r) => (
                    <Badge key={r} variant="secondary" className="mr-1">
                      {r}
                    </Badge>
                  ))}
                </span>
                <span>{formatAge(n.age_seconds)} old</span>
                {n.kubelet_version && <span>{n.kubelet_version}</span>}
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-2 text-sm">
              <div className="flex items-center gap-4">
                <div className="flex items-center gap-1">
                  <Cpu className="h-4 w-4 text-muted-foreground" />
                  <span className="font-mono">{formatQuantity(n.allocatable_cpu)}</span>
                </div>
                <div className="flex items-center gap-1">
                  <HardDrive className="h-4 w-4 text-muted-foreground" />
                  <span className="font-mono">{n.allocatable_memory ?? "—"}</span>
                </div>
              </div>
              <div className="grid grid-cols-2 gap-x-4 gap-y-1 text-xs text-muted-foreground">
                <div>IP</div>
                <div className="font-mono text-foreground">{n.internal_ip ?? "—"}</div>
                <div>OS</div>
                <div className="text-foreground">{n.os_image ?? "—"}</div>
                <div>Kernel</div>
                <div className="font-mono text-foreground">{n.kernel_version ?? "—"}</div>
                <div>Runtime</div>
                <div className="font-mono text-foreground">{n.container_runtime ?? "—"}</div>
              </div>
              {storage?.[n.name] && storage[n.name].length > 0 && (
                <NodeStorageSection drives={storage[n.name]} />
              )}
            </CardContent>
          </Card>
        ))}
      </div>
    </div>
  );
}

/** Per-drive capacity bars for one node. Thresholds match the storage
 * containers panel: green <70%, amber ≥70%, red ≥90%. */
function NodeStorageSection({ drives }: { drives: NodeDrive[] }) {
  return (
    <div className="pt-2 border-t space-y-2">
      <div className="flex items-center gap-1 text-xs font-medium text-muted-foreground">
        <HardDrive className="h-3.5 w-3.5" /> Storage
      </div>
      {drives.map((d) => {
        const pct = Math.min(d.used_percent, 100);
        const barColor =
          d.used_percent >= 90 ? "bg-red-500"
            : d.used_percent >= 70 ? "bg-amber-500"
            : "bg-green-500";
        return (
          <div key={`${d.device}:${d.mountpoint}`} className="space-y-0.5">
            <div className="flex items-baseline justify-between gap-2 text-xs">
              <span className="font-mono truncate" title={`${d.device} (${d.fstype})`}>
                {d.mountpoint}
              </span>
              <span className="text-muted-foreground whitespace-nowrap">
                {formatBytes(d.used_bytes)} / {formatBytes(d.size_bytes)} · {formatBytes(d.avail_bytes)} free
              </span>
            </div>
            <div
              className="h-1.5 w-full rounded bg-muted overflow-hidden"
              role="progressbar"
              aria-valuenow={Math.round(d.used_percent)}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-label={`${d.mountpoint} disk usage`}
              title={`${d.used_percent}% used`}
            >
              <div className={`h-full ${barColor}`} style={{ width: `${pct}%` }} />
            </div>
          </div>
        );
      })}
    </div>
  );
}
