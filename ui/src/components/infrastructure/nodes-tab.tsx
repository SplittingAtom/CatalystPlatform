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
import { listK8sNodes } from "@/lib/api/infrastructure";
import type { K8sNode } from "@/types/infrastructure";
import { formatAge, formatQuantity } from "./k8s-format";

export function NodesTab() {
  const [nodes, setNodes] = useState<K8sNode[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    const result = await listK8sNodes();
    if (result.data) {
      setNodes(result.data.nodes);
      setError(null);
    } else {
      setError(result.error || "Failed to load nodes");
    }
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
            </CardContent>
          </Card>
        ))}
      </div>
    </div>
  );
}
