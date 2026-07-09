"use client";

import { useCallback, useEffect, useState } from "react";
import { Box, FileText, Info, RefreshCw, XCircle } from "lucide-react";
import { Card, CardContent } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { listK8sNamespaces, listK8sPods } from "@/lib/api/infrastructure";
import type { K8sNamespace, K8sPodSummary } from "@/types/infrastructure";
import { formatAge } from "./k8s-format";
import { PodDetailsDialog } from "./pod-details-dialog";
import { PodLogsDialog } from "./pod-logs-dialog";

const ALL_NAMESPACES = "__all__";
const ANY_STATUS = "__any__";

const STATUS_OPTIONS = ["Running", "Pending", "Succeeded", "Failed", "Unknown"];

export function PodsTab() {
  const [pods, setPods] = useState<K8sPodSummary[]>([]);
  const [namespaces, setNamespaces] = useState<K8sNamespace[]>([]);
  const [namespace, setNamespace] = useState<string>(ALL_NAMESPACES);
  const [status, setStatus] = useState<string>(ANY_STATUS);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [detailsTarget, setDetailsTarget] = useState<K8sPodSummary | null>(null);
  const [logsTarget, setLogsTarget] = useState<K8sPodSummary | null>(null);

  const load = useCallback(async () => {
    const params: { namespace?: string; status?: string } = {};
    if (namespace !== ALL_NAMESPACES) params.namespace = namespace;
    if (status !== ANY_STATUS) params.status = status;
    const result = await listK8sPods(Object.keys(params).length ? params : undefined);
    if (result.data) {
      setPods(result.data.pods);
      setError(null);
    } else {
      setError(result.error || "Failed to load pods");
    }
    setLoading(false);
  }, [namespace, status]);

  useEffect(() => {
    listK8sNamespaces().then((r) => {
      if (r.data) setNamespaces(r.data.namespaces);
    });
  }, []);

  useEffect(() => {
    setLoading(true);
    load();
  }, [load]);

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between flex-wrap gap-2">
        <div className="flex items-center gap-2 flex-wrap">
          <Select value={namespace} onValueChange={setNamespace}>
            <SelectTrigger className="w-56">
              <SelectValue placeholder="All namespaces" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL_NAMESPACES}>All namespaces</SelectItem>
              {namespaces.map((n) => (
                <SelectItem key={n.name} value={n.name}>
                  {n.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Select value={status} onValueChange={setStatus}>
            <SelectTrigger className="w-44">
              <SelectValue placeholder="Any status" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ANY_STATUS}>Any status</SelectItem>
              {STATUS_OPTIONS.map((s) => (
                <SelectItem key={s} value={s}>
                  {s}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <span className="text-sm text-muted-foreground">
            {pods.length} {pods.length === 1 ? "pod" : "pods"}
          </span>
        </div>
        <Button variant="outline" size="sm" onClick={load} disabled={loading}>
          <RefreshCw className={`h-4 w-4 mr-2 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </Button>
      </div>

      {error ? (
        <Card>
          <CardContent className="py-8 text-center space-y-3">
            <XCircle className="h-10 w-10 mx-auto text-destructive" />
            <div className="text-sm text-muted-foreground">{error}</div>
            <Button variant="outline" size="sm" onClick={load}>
              Retry
            </Button>
          </CardContent>
        </Card>
      ) : loading ? (
        <Skeleton className="h-64 w-full" />
      ) : pods.length === 0 ? (
        <Card>
          <CardContent className="py-8 text-center text-sm text-muted-foreground">
            <Box className="h-10 w-10 mx-auto mb-2 opacity-50" />
            No pods match the current filters.
          </CardContent>
        </Card>
      ) : (
        <Card>
          <CardContent className="p-0">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Name</TableHead>
                  <TableHead>Namespace</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Ready</TableHead>
                  <TableHead>Restarts</TableHead>
                  <TableHead>Age</TableHead>
                  <TableHead>Node</TableHead>
                  <TableHead className="text-right">Actions</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {pods.map((p) => (
                  <TableRow key={`${p.namespace}/${p.name}`}>
                    <TableCell className="font-medium font-mono text-xs">{p.name}</TableCell>
                    <TableCell className="font-mono text-xs">{p.namespace}</TableCell>
                    <TableCell>
                      <Badge
                        variant={
                          p.phase === "Running" || p.phase === "Succeeded"
                            ? "default"
                            : p.phase === "Failed"
                              ? "destructive"
                              : "secondary"
                        }
                      >
                        {p.phase}
                      </Badge>
                    </TableCell>
                    <TableCell className="text-xs">{p.ready}</TableCell>
                    <TableCell className="text-xs">
                      {p.restart_count > 0 ? (
                        <Badge variant={p.restart_count > 5 ? "destructive" : "secondary"}>
                          {p.restart_count}
                        </Badge>
                      ) : (
                        "0"
                      )}
                    </TableCell>
                    <TableCell className="text-xs">{formatAge(p.age_seconds)}</TableCell>
                    <TableCell className="font-mono text-xs">
                      {p.node?.split(".")[0] ?? "—"}
                    </TableCell>
                    <TableCell className="text-right">
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => setDetailsTarget(p)}
                        title="Details"
                      >
                        <Info className="h-4 w-4" />
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => setLogsTarget(p)}
                        title="Logs"
                      >
                        <FileText className="h-4 w-4" />
                      </Button>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      )}

      <PodDetailsDialog
        pod={detailsTarget}
        open={!!detailsTarget}
        onOpenChange={(open) => !open && setDetailsTarget(null)}
      />
      <PodLogsDialog
        pod={logsTarget}
        open={!!logsTarget}
        onOpenChange={(open) => !open && setLogsTarget(null)}
      />
    </div>
  );
}
