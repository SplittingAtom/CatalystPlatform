"use client";

import { useEffect, useRef, useState } from "react";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { getWorkspaceLogs } from "@/lib/api/compute";

interface Props {
  workspaceId: string;
  workspaceName: string;
  open: boolean;
  onOpenChange: (v: boolean) => void;
}

export function WorkspaceLogsDialog({
  workspaceId,
  workspaceName,
  open,
  onOpenChange,
}: Props) {
  const [logs, setLogs] = useState<string>("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const preRef = useRef<HTMLPreElement | null>(null);

  async function load() {
    setLoading(true);
    setError(null);
    const r = await getWorkspaceLogs(workspaceId, 500);
    setLoading(false);
    if (r.error) setError(r.error);
    else setLogs(r.data?.logs ?? "");
  }

  useEffect(() => {
    if (!open) return;
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, workspaceId]);

  useEffect(() => {
    if (preRef.current) {
      preRef.current.scrollTop = preRef.current.scrollHeight;
    }
  }, [logs]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-4xl">
        <DialogHeader>
          <DialogTitle className="flex items-center justify-between">
            <span>Logs — {workspaceName}</span>
            <Button
              variant="outline"
              size="sm"
              onClick={load}
              disabled={loading}
            >
              <RefreshCw className="h-3.5 w-3.5 mr-1" /> Refresh
            </Button>
          </DialogTitle>
        </DialogHeader>
        {error && (
          <div className="text-sm text-red-600 dark:text-red-400">{error}</div>
        )}
        <pre
          ref={preRef}
          className="text-[11px] font-mono bg-black text-green-200 p-3 rounded max-h-[60vh] overflow-auto whitespace-pre-wrap"
        >
          {loading ? "Loading…" : logs || "(no logs)"}
        </pre>
      </DialogContent>
    </Dialog>
  );
}
