"use client";

import { useEffect, useRef } from "react";
import { ChevronDown, ChevronRight, CheckCircle2, XCircle, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import type { BuildStatus } from "@/lib/terminal-config-api";

interface BuildLogPanelProps {
  buildStatus: BuildStatus | null;
  expanded: boolean;
  onToggle: () => void;
}

export function BuildLogPanel({ buildStatus, expanded, onToggle }: BuildLogPanelProps) {
  const logRef = useRef<HTMLPreElement>(null);

  useEffect(() => {
    if (expanded && logRef.current) {
      logRef.current.scrollTop = logRef.current.scrollHeight;
    }
  }, [buildStatus?.logs, expanded]);

  if (!buildStatus) {
    return null;
  }

  const statusIcon = {
    building: <Loader2 className="h-4 w-4 animate-spin text-yellow-500" />,
    success: <CheckCircle2 className="h-4 w-4 text-green-500" />,
    failed: <XCircle className="h-4 w-4 text-red-500" />,
  }[buildStatus.status];

  const statusLabel = {
    building: "Building...",
    success: "Build succeeded",
    failed: "Build failed",
  }[buildStatus.status];

  const elapsed = buildStatus.duration_seconds
    ?? (Date.now() / 1000 - buildStatus.started_at);

  return (
    <div className="border rounded-md">
      <Button
        variant="ghost"
        className="w-full justify-start gap-2 px-3 py-2 h-auto font-normal"
        onClick={onToggle}
      >
        {expanded ? (
          <ChevronDown className="h-4 w-4 flex-shrink-0" />
        ) : (
          <ChevronRight className="h-4 w-4 flex-shrink-0" />
        )}
        <span className="font-medium">Build Output</span>
        <span className="flex items-center gap-1.5 ml-auto text-sm">
          {statusIcon}
          <span className="text-muted-foreground">{statusLabel}</span>
          <span className="text-muted-foreground tabular-nums">
            ({elapsed.toFixed(1)}s)
          </span>
        </span>
      </Button>

      {expanded && (
        <pre
          ref={logRef}
          className="mx-3 mb-3 p-3 bg-zinc-950 text-zinc-300 text-xs font-mono rounded overflow-auto max-h-80 leading-relaxed"
        >
          {buildStatus.logs || "Waiting for output..."}
        </pre>
      )}
    </div>
  );
}
