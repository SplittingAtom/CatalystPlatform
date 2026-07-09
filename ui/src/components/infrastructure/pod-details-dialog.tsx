"use client";

import { useEffect, useState } from "react";
import { CheckCircle2, Loader2, XCircle } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Badge } from "@/components/ui/badge";
import { getK8sPod } from "@/lib/api/infrastructure";
import type { K8sPodDetails, K8sPodSummary } from "@/types/infrastructure";
import { formatAge } from "./k8s-format";

interface PodDetailsDialogProps {
  pod: K8sPodSummary | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

export function PodDetailsDialog({ pod, open, onOpenChange }: PodDetailsDialogProps) {
  const [details, setDetails] = useState<K8sPodDetails | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open || !pod) return;
    setLoading(true);
    setDetails(null);
    setError(null);
    getK8sPod(pod.namespace, pod.name).then((r) => {
      if (r.data) setDetails(r.data);
      else setError(r.error || "Failed to load pod details");
      setLoading(false);
    });
  }, [open, pod]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-3xl max-h-[85vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Pod Details</DialogTitle>
          <DialogDescription className="font-mono text-xs">
            {pod ? `${pod.namespace}/${pod.name}` : ""}
          </DialogDescription>
        </DialogHeader>

        {loading ? (
          <div className="flex items-center justify-center py-12">
            <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
          </div>
        ) : error ? (
          <div className="flex flex-col items-center justify-center py-8 gap-2 text-center">
            <XCircle className="h-8 w-8 text-destructive" />
            <div className="text-sm text-muted-foreground">{error}</div>
          </div>
        ) : details ? (
          <div className="space-y-5">
            <Section title="Status">
              <Grid>
                <Field label="Phase">
                  <Badge variant={details.phase === "Running" ? "default" : "secondary"}>
                    {details.phase}
                  </Badge>
                </Field>
                <Field label="Ready">{details.ready}</Field>
                <Field label="Restarts">{details.restart_count}</Field>
                <Field label="Age">{formatAge(details.age_seconds)}</Field>
                <Field label="Node">
                  <span className="font-mono text-xs">{details.node ?? "—"}</span>
                </Field>
                <Field label="Pod IP">
                  <span className="font-mono text-xs">{details.pod_ip ?? "—"}</span>
                </Field>
                <Field label="QoS">{details.qos_class ?? "—"}</Field>
                <Field label="Started">
                  <span className="text-xs">{details.start_time ?? "—"}</span>
                </Field>
              </Grid>
            </Section>

            {details.container_statuses.length > 0 && (
              <Section title="Containers">
                <div className="space-y-2">
                  {details.container_statuses.map((c) => (
                    <ContainerRow key={c.name} c={c} />
                  ))}
                </div>
              </Section>
            )}

            {details.init_container_statuses.length > 0 && (
              <Section title="Init Containers">
                <div className="space-y-2">
                  {details.init_container_statuses.map((c) => (
                    <ContainerRow key={c.name} c={c} />
                  ))}
                </div>
              </Section>
            )}

            {details.conditions.length > 0 && (
              <Section title="Conditions">
                <div className="grid grid-cols-2 gap-x-6 gap-y-1 text-sm">
                  {details.conditions.map((c) => (
                    <div key={c.type} className="flex items-center gap-2">
                      {c.status === "True" ? (
                        <CheckCircle2 className="h-3 w-3 text-green-500" />
                      ) : (
                        <XCircle className="h-3 w-3 text-red-500" />
                      )}
                      <span>{c.type}</span>
                      {c.reason && (
                        <span className="text-xs text-muted-foreground">({c.reason})</span>
                      )}
                    </div>
                  ))}
                </div>
              </Section>
            )}

            {Object.keys(details.labels).length > 0 && (
              <Section title="Labels">
                <KvList items={details.labels} />
              </Section>
            )}
          </div>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div>
      <h4 className="text-sm font-medium mb-2">{title}</h4>
      {children}
    </div>
  );
}

function Grid({ children }: { children: React.ReactNode }) {
  return <div className="grid grid-cols-2 md:grid-cols-4 gap-x-4 gap-y-2">{children}</div>;
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className="text-sm">{children}</div>
    </div>
  );
}

function ContainerRow({
  c,
}: {
  c: {
    name: string;
    image: string;
    ready: boolean;
    restart_count: number;
    state: string;
    state_reason: string | null;
  };
}) {
  return (
    <div className="rounded border p-2 text-sm flex items-center gap-3 flex-wrap">
      {c.ready ? (
        <CheckCircle2 className="h-4 w-4 text-green-500" />
      ) : (
        <XCircle className="h-4 w-4 text-red-500" />
      )}
      <span className="font-medium">{c.name}</span>
      <Badge variant={c.state === "running" ? "default" : "secondary"}>
        {c.state}
        {c.state_reason ? `: ${c.state_reason}` : ""}
      </Badge>
      <span className="text-xs text-muted-foreground">restarts: {c.restart_count}</span>
      <span className="font-mono text-xs text-muted-foreground truncate flex-1 min-w-0">
        {c.image}
      </span>
    </div>
  );
}

function KvList({ items }: { items: Record<string, string> }) {
  const entries = Object.entries(items);
  return (
    <div className="grid grid-cols-1 md:grid-cols-2 gap-x-6 gap-y-1 text-xs font-mono">
      {entries.map(([k, v]) => (
        <div key={k} className="truncate">
          <span className="text-muted-foreground">{k}</span>={v}
        </div>
      ))}
    </div>
  );
}
