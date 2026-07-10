"use client";

import { useCallback, useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { adminClusterMetrics } from "@/lib/api/compute";
import type { ClusterMetrics } from "@/types/compute";

export function ClusterPanel() {
  const [metrics, setMetrics] = useState<ClusterMetrics | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    const r = await adminClusterMetrics();
    setLoading(false);
    if (r.error) setError(r.error);
    else if (r.data) {
      setMetrics(r.data);
      setError(null);
    }
  }, []);

  useEffect(() => {
    load();
    const interval = setInterval(load, 10_000);
    return () => clearInterval(interval);
  }, [load]);

  if (loading && !metrics) {
    return <div className="text-muted-foreground">Loading cluster metrics…</div>;
  }
  if (error) {
    return <div className="text-sm text-red-600">{error}</div>;
  }
  if (!metrics) return null;

  const cpuPercent =
    metrics.total_cpu_cores > 0
      ? Math.round((metrics.used_cpu_cores / metrics.total_cpu_cores) * 100)
      : 0;
  const memPercent =
    metrics.total_memory_gib > 0
      ? Math.round((metrics.used_memory_gib / metrics.total_memory_gib) * 100)
      : 0;

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h3 className="text-lg font-semibold">Cluster</h3>
        <Button variant="outline" size="sm" onClick={load}>
          <RefreshCw className="h-3.5 w-3.5 mr-1" /> Refresh
        </Button>
      </div>

      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-xs text-muted-foreground">Nodes</CardTitle>
          </CardHeader>
          <CardContent>
            <div className="text-2xl font-semibold">
              {metrics.nodes_ready}/{metrics.nodes_total}
            </div>
            <div className="text-xs text-muted-foreground">ready</div>
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-xs text-muted-foreground">CPU</CardTitle>
          </CardHeader>
          <CardContent>
            <div className="text-2xl font-semibold">{cpuPercent}%</div>
            <div className="text-xs text-muted-foreground">
              {metrics.used_cpu_cores.toFixed(1)} /{" "}
              {metrics.total_cpu_cores.toFixed(1)} cores
            </div>
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-xs text-muted-foreground">Memory</CardTitle>
          </CardHeader>
          <CardContent>
            <div className="text-2xl font-semibold">{memPercent}%</div>
            <div className="text-xs text-muted-foreground">
              {metrics.used_memory_gib.toFixed(1)} /{" "}
              {metrics.total_memory_gib.toFixed(1)} GiB
            </div>
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-xs text-muted-foreground">
              Workspace pods
            </CardTitle>
          </CardHeader>
          <CardContent>
            <div className="text-2xl font-semibold">{metrics.workspace_pods}</div>
            <div className="text-xs text-muted-foreground">
              of {metrics.total_pods} total
            </div>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-sm">Nodes</CardTitle>
        </CardHeader>
        <CardContent className="p-0">
          <table className="w-full text-sm">
            <thead className="text-xs text-muted-foreground uppercase border-b">
              <tr>
                <th className="text-left font-medium p-3">Name</th>
                <th className="text-left font-medium p-3">Status</th>
                <th className="text-right font-medium p-3">CPU</th>
                <th className="text-right font-medium p-3">Memory</th>
              </tr>
            </thead>
            <tbody>
              {metrics.nodes.map((n) => (
                <tr key={n.name} className="border-b last:border-b-0">
                  <td className="p-3 font-mono">{n.name}</td>
                  <td className="p-3">
                    <span
                      className={
                        n.ready
                          ? "text-green-600 dark:text-green-400"
                          : "text-red-600 dark:text-red-400"
                      }
                    >
                      {n.ready ? "Ready" : "Not ready"}
                    </span>
                  </td>
                  <td className="p-3 text-right">
                    {(n.used_cpu_cores ?? 0).toFixed(2)} /{" "}
                    {n.cpu_cores.toFixed(1)} cores
                  </td>
                  <td className="p-3 text-right">
                    {(n.used_memory_gib ?? 0).toFixed(1)} /{" "}
                    {n.memory_gib.toFixed(1)} GiB
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </CardContent>
      </Card>
    </div>
  );
}
