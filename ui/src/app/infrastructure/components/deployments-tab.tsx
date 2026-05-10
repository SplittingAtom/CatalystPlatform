"use client";

import { useCallback, useEffect, useState } from "react";
import { Layers, RefreshCw, XCircle } from "lucide-react";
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
import {
  listK8sDeployments,
  listK8sNamespaces,
} from "@/lib/api/infrastructure";
import type { K8sDeployment, K8sNamespace } from "@/types/infrastructure";
import { formatAge } from "./k8s-format";

const ALL_NAMESPACES = "__all__";

export function DeploymentsTab() {
  const [deployments, setDeployments] = useState<K8sDeployment[]>([]);
  const [namespaces, setNamespaces] = useState<K8sNamespace[]>([]);
  const [namespace, setNamespace] = useState<string>(ALL_NAMESPACES);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    const result = await listK8sDeployments(
      namespace === ALL_NAMESPACES ? undefined : { namespace }
    );
    if (result.data) {
      setDeployments(result.data.deployments);
      setError(null);
    } else {
      setError(result.error || "Failed to load deployments");
    }
    setLoading(false);
  }, [namespace]);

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
        <div className="flex items-center gap-2">
          <Select value={namespace} onValueChange={setNamespace}>
            <SelectTrigger className="w-64">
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
          <span className="text-sm text-muted-foreground">
            {deployments.length} {deployments.length === 1 ? "deployment" : "deployments"}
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
      ) : deployments.length === 0 ? (
        <Card>
          <CardContent className="py-8 text-center text-sm text-muted-foreground">
            <Layers className="h-10 w-10 mx-auto mb-2 opacity-50" />
            No deployments found.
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
                  <TableHead>Ready</TableHead>
                  <TableHead>Strategy</TableHead>
                  <TableHead>Age</TableHead>
                  <TableHead>Image</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {deployments.map((d) => {
                  const ready = d.replicas_ready === d.replicas_desired;
                  return (
                    <TableRow key={`${d.namespace}/${d.name}`}>
                      <TableCell className="font-medium">{d.name}</TableCell>
                      <TableCell className="font-mono text-xs">{d.namespace}</TableCell>
                      <TableCell>
                        <Badge variant={ready ? "default" : "secondary"}>
                          {d.replicas_ready}/{d.replicas_desired}
                        </Badge>
                      </TableCell>
                      <TableCell className="text-xs">{d.strategy}</TableCell>
                      <TableCell className="text-xs">{formatAge(d.age_seconds)}</TableCell>
                      <TableCell className="font-mono text-xs truncate max-w-xs">
                        {d.images[0] ?? "—"}
                        {d.images.length > 1 && (
                          <span className="text-muted-foreground"> +{d.images.length - 1}</span>
                        )}
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
