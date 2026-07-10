"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { CheckCircle2, Loader2, XCircle } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  adminLatestBuild,
  adminRuntimeBuildLogs,
} from "@/lib/api/compute";
import type { ComputeBuild } from "@/types/compute";

interface BuildProgressDialogProps {
  runtimeId: string | null;
  runtimeName: string;
  onClose: () => void;
  onCompleted: (build: ComputeBuild) => void;
}

const TERMINAL_STATUSES = new Set(["complete", "failed"]);

/**
 * Live progress panel for a Kaniko runtime build. Polls the `/logs` and
 * `/builds/latest` endpoints every 2s until the build finishes, showing the
 * scrolling Kaniko output and final status badge.
 */
export function BuildProgressDialog({
  runtimeId,
  runtimeName,
  onClose,
  onCompleted,
}: BuildProgressDialogProps) {
  const [status, setStatus] = useState<string>("pending");
  const [logs, setLogs] = useState<string>("");
  const [build, setBuild] = useState<ComputeBuild | null>(null);
  const [finished, setFinished] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const logRef = useRef<HTMLPreElement | null>(null);
  const [autoScroll, setAutoScroll] = useState(true);

  const open = runtimeId !== null;

  const tick = useCallback(async () => {
    if (!runtimeId) return;
    const [logsRes, buildRes] = await Promise.all([
      adminRuntimeBuildLogs(runtimeId),
      adminLatestBuild(runtimeId),
    ]);
    if (logsRes.data) {
      setLogs(logsRes.data.logs ?? "");
      setStatus(logsRes.data.status ?? "pending");
    } else if (logsRes.error) {
      setError(logsRes.error);
    }
    if (buildRes.data) {
      setBuild(buildRes.data);
      const s = buildRes.data.status;
      if (TERMINAL_STATUSES.has(s)) {
        setStatus(s);
        setFinished(true);
        onCompleted(buildRes.data);
      }
    }
  }, [runtimeId, onCompleted]);

  useEffect(() => {
    if (!runtimeId) {
      setStatus("pending");
      setLogs("");
      setBuild(null);
      setFinished(false);
      setError(null);
      return;
    }
    void tick();
    const timer = setInterval(() => {
      if (!finished) void tick();
    }, 2000);
    return () => clearInterval(timer);
  }, [runtimeId, finished, tick]);

  // Auto-scroll to the bottom whenever logs grow, unless the user has
  // scrolled up manually.
  useEffect(() => {
    if (!autoScroll) return;
    const el = logRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [logs, autoScroll]);

  const onLogScroll = () => {
    const el = logRef.current;
    if (!el) return;
    const atBottom =
      el.scrollHeight - el.clientHeight - el.scrollTop < 24;
    setAutoScroll(atBottom);
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        // Block closing while a build is in flight so users don't accidentally
        // dismiss and think they cancelled it.
        if (!next && !finished) return;
        if (!next) onClose();
      }}
    >
      <DialogContent className="sm:max-w-none w-[min(96vw,1100px)] max-h-[90vh] overflow-hidden flex flex-col">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-3">
            Building {runtimeName}
            {build?.version_number != null && (
              <Badge variant="outline" className="font-mono text-[11px]">
                v{build.version_number}
              </Badge>
            )}
            <StatusBadge status={status} />
          </DialogTitle>
          <DialogDescription>
            Kaniko is building the image in-cluster and pushing to the registry.
            This window auto-updates — leave it open until the build completes.
          </DialogDescription>
        </DialogHeader>

        {error && (
          <div className="text-sm text-red-600 dark:text-red-400">{error}</div>
        )}

        <pre
          ref={logRef}
          onScroll={onLogScroll}
          className="flex-1 min-h-[240px] font-mono text-[11px] leading-snug bg-black text-green-200 rounded-md p-3 overflow-auto whitespace-pre-wrap"
        >
          {logs || (finished ? "(no logs)" : "Waiting for build to start…")}
        </pre>

        <DialogFooter className="flex items-center justify-between gap-2">
          <div className="text-xs text-muted-foreground">
            {autoScroll
              ? "Auto-scrolling to newest output"
              : "Scroll paused — scroll to bottom to resume"}
          </div>
          <div className="flex gap-2">
            {!autoScroll && (
              <Button
                size="sm"
                variant="outline"
                onClick={() => {
                  setAutoScroll(true);
                  const el = logRef.current;
                  if (el) el.scrollTop = el.scrollHeight;
                }}
              >
                Jump to bottom
              </Button>
            )}
            <Button
              onClick={onClose}
              disabled={!finished}
              variant={finished ? "default" : "outline"}
            >
              {finished ? "Close" : "Building…"}
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function StatusBadge({ status }: { status: string }) {
  if (status === "complete") {
    return (
      <Badge variant="outline" className="bg-green-500/10 text-green-700 border-green-500/40 dark:text-green-400">
        <CheckCircle2 className="h-3 w-3 mr-1" />
        complete
      </Badge>
    );
  }
  if (status === "failed") {
    return (
      <Badge variant="outline" className="bg-red-500/10 text-red-700 border-red-500/40 dark:text-red-400">
        <XCircle className="h-3 w-3 mr-1" />
        failed
      </Badge>
    );
  }
  return (
    <Badge variant="outline" className="bg-blue-500/10 text-blue-700 border-blue-500/40 dark:text-blue-400 animate-pulse">
      <Loader2 className="h-3 w-3 mr-1 animate-spin" />
      {status}
    </Badge>
  );
}
