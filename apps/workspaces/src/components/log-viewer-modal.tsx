"use client";

import { FileText, X } from "lucide-react";
import { LogViewer } from "./log-viewer";

/**
 * Modal host for the streaming LogViewer — replaces the old poll-and-replace
 * LogsModal on the Runtimes page and the project workloads grid.
 */
export function LogViewerModal({ runtimeId, name, onClose }:
  { runtimeId: string; name: string; onClose: () => void }) {
  return (
    <div className="fixed inset-0 z-50 bg-black/50 flex items-center justify-center p-4">
      <div className="bg-card border rounded-lg w-full max-w-4xl h-[85vh] flex flex-col">
        <div className="flex items-center gap-2 p-3 border-b shrink-0">
          <FileText className="h-4 w-4 text-primary" />
          <span className="font-semibold">Logs — {name}</span>
          <span className="inline-flex items-center gap-1 rounded-full border border-status-success/50 bg-status-success/10 text-status-success px-2 py-0.5 text-[11px]">
            <span className="h-1.5 w-1.5 rounded-full bg-status-success animate-pulse" /> live
          </span>
          <button onClick={onClose} className="ml-auto p-1 rounded hover:bg-secondary">
            <X className="h-4 w-4" /></button>
        </div>
        <LogViewer runtimeId={runtimeId} className="flex-1" />
      </div>
    </div>
  );
}
