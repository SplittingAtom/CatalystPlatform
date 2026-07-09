"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Loader2, RefreshCw, XCircle } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { getK8sPod, getK8sPodLogs } from "@/lib/api/infrastructure";
import type { K8sPodSummary } from "@/types/infrastructure";

interface PodLogsDialogProps {
  pod: K8sPodSummary | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

export function PodLogsDialog({ pod, open, onOpenChange }: PodLogsDialogProps) {
  const [containers, setContainers] = useState<string[]>([]);
  const [container, setContainer] = useState<string>("");
  const [tail, setTail] = useState("200");
  const [previous, setPrevious] = useState(false);
  const [logs, setLogs] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const scrollRef = useRef<HTMLPreElement>(null);

  // When dialog opens, fetch container names from pod details so the user
  // can pick which container's logs to tail (the API would otherwise reject
  // the request if a pod has multiple containers and none is specified).
  useEffect(() => {
    if (!open || !pod) return;
    getK8sPod(pod.namespace, pod.name).then((r) => {
      if (r.data) {
        const all = r.data.container_statuses.map((c) => c.name);
        setContainers(all);
        setContainer((prev) => prev || all[0] || "");
      }
    });
  }, [open, pod]);

  const load = useCallback(async () => {
    if (!pod || !container) return;
    setLoading(true);
    const r = await getK8sPodLogs(pod.namespace, pod.name, {
      container,
      tail: parseInt(tail),
      timestamps: true,
      previous,
    });
    if (r.data) {
      setLogs(r.data.logs);
      setError(null);
    } else {
      setError(r.error || "Failed to load logs");
    }
    setLoading(false);
  }, [pod, container, tail, previous]);

  useEffect(() => {
    if (open && container) load();
  }, [open, container, tail, previous, load]);

  // Auto-scroll to the bottom whenever new content arrives.
  useEffect(() => {
    if (scrollRef.current) scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
  }, [logs]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-5xl max-h-[85vh] flex flex-col">
        <DialogHeader>
          <DialogTitle>Pod Logs</DialogTitle>
          <DialogDescription className="font-mono text-xs">
            {pod ? `${pod.namespace}/${pod.name}` : ""}
          </DialogDescription>
        </DialogHeader>

        <div className="flex items-center gap-3 flex-wrap">
          {containers.length > 1 && (
            <Select value={container} onValueChange={setContainer}>
              <SelectTrigger className="w-48">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {containers.map((c) => (
                  <SelectItem key={c} value={c}>
                    {c}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          )}
          <Select value={tail} onValueChange={setTail}>
            <SelectTrigger className="w-32">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="50">50 lines</SelectItem>
              <SelectItem value="200">200 lines</SelectItem>
              <SelectItem value="500">500 lines</SelectItem>
              <SelectItem value="2000">2000 lines</SelectItem>
            </SelectContent>
          </Select>
          <div className="flex items-center gap-2">
            <Switch id="previous" checked={previous} onCheckedChange={setPrevious} />
            <Label htmlFor="previous" className="text-sm">
              Previous container
            </Label>
          </div>
          <Button variant="outline" size="sm" onClick={load} disabled={loading} className="ml-auto">
            <RefreshCw className={`h-4 w-4 mr-2 ${loading ? "animate-spin" : ""}`} />
            Refresh
          </Button>
        </div>

        <div className="flex-1 min-h-0 overflow-hidden rounded-md border bg-muted">
          {loading && !logs ? (
            <div className="flex items-center justify-center h-full">
              <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
            </div>
          ) : error ? (
            <div className="flex flex-col items-center justify-center h-full text-center p-4 gap-2">
              <XCircle className="h-8 w-8 text-destructive" />
              <div className="text-sm text-muted-foreground">{error}</div>
            </div>
          ) : (
            <pre
              ref={scrollRef}
              className="h-full overflow-auto p-3 text-xs font-mono whitespace-pre"
            >
              {logs || "(no log output)"}
            </pre>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
