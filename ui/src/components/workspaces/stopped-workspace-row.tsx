"use client";

import { useState } from "react";
import { ChevronRight, HardDrive, Lock, Play, Trash2 } from "lucide-react";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { deleteWorkspace, startWorkspace } from "@/lib/api/compute";
import type { Workspace, WorkspaceStatus } from "@/types/compute";

const STATUS_LABEL: Record<WorkspaceStatus, string> = {
  pending: "PENDING",
  provisioning: "PROVISIONING",
  ready: "READY",
  stopped: "STOPPED",
  starting: "STARTING",
  stopping: "STOPPING",
  terminating: "TERMINATING",
  terminated: "TERMINATED",
  error: "ERROR",
};

interface Props {
  workspace: Workspace;
  onChange: () => void;
}

export function StoppedWorkspaceRow({ workspace: ws, onChange }: Props) {
  const [expanded, setExpanded] = useState(false);
  const [busy, setBusy] = useState<null | "start" | "delete">(null);
  const [error, setError] = useState<string | null>(null);

  const canAdmin = ws.effective_access === "admin";
  const canEdit = canAdmin || ws.effective_access === "editor";

  async function handleStart() {
    setBusy("start");
    setError(null);
    const r = await startWorkspace(ws.id);
    setBusy(null);
    if (r.error) setError(r.error);
    else onChange();
  }

  async function handleDelete() {
    setBusy("delete");
    setError(null);
    const r = await deleteWorkspace(ws.id);
    setBusy(null);
    if (r.error) setError(r.error);
    else onChange();
  }

  const isTransitioning =
    ws.status === "provisioning" ||
    ws.status === "starting" ||
    ws.status === "stopping" ||
    ws.status === "terminating";
  const statusLabel = STATUS_LABEL[ws.status] ?? ws.status.toUpperCase();

  return (
    <div className="border rounded-md bg-white text-black overflow-hidden">
      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        className="w-full flex items-start gap-3 px-4 py-2.5 hover:bg-neutral-50 text-left"
      >
        <div className="pt-1">
          <ChevronRight
            className={`h-3 w-3 transition-transform ${expanded ? "rotate-90" : ""}`}
          />
        </div>
        <div className="flex-1 min-w-0">
          <div className="flex items-baseline gap-2 flex-wrap">
            <span className="font-mono font-bold text-sm truncate">
              {ws.name}
            </span>
            <span className="text-xs text-neutral-500 font-mono truncate">
              {ws.runtime_name ?? ws.runtime_slug ?? "—"}
            </span>
          </div>
          <div className="text-xs text-neutral-500 font-mono mt-0.5 truncate">
            {(ws.description || ws.package_name) && (
              <span>{ws.description ?? ws.package_name} </span>
            )}
            <span className={isTransitioning ? "text-amber-600 animate-pulse" : ""}>
              {statusLabel}
            </span>
          </div>
        </div>
        <div className="flex items-center gap-1.5 text-[11px] text-neutral-400 font-mono shrink-0 pt-1">
          <HardDrive className="h-3 w-3" />
          <span>—</span>
          <Lock
            className={`h-3 w-3 ml-1 ${
              ws.locked ? "text-neutral-700" : "text-neutral-300"
            }`}
          />
        </div>
      </button>

      {expanded && (
        <div className="px-4 pb-3 pt-1 border-t bg-neutral-50/60">
          <div className="grid grid-cols-3 gap-2 text-[11px] font-mono text-neutral-600 mb-3">
            <Cell label="CPU" value={`${ws.cpus}`} />
            <Cell
              label="MEM"
              value={`${(ws.memory_mb / 1024).toFixed(1)} GiB`}
            />
            <Cell label="DISK" value={`${ws.storage_gb} GiB`} />
          </div>
          {ws.status_message && (
            <div className="text-[11px] text-neutral-500 font-mono italic mb-2">
              {ws.status_message}
            </div>
          )}
          {error && (
            <div className="text-[11px] text-red-600 font-mono mb-2">{error}</div>
          )}
          <div className="flex items-center gap-2">
            {canEdit && (ws.status === "stopped" || ws.status === "error") && (
              <button
                type="button"
                onClick={handleStart}
                disabled={busy !== null}
                className="h-7 px-3 text-[10px] font-mono font-semibold tracking-wider rounded border border-green-500/60 text-green-700 hover:bg-green-50 disabled:opacity-40 inline-flex items-center"
              >
                <Play className="h-3 w-3 mr-1" />
                START
              </button>
            )}
            {canAdmin && !ws.locked && ws.status !== "terminating" && (
              <AlertDialog>
                <AlertDialogTrigger asChild>
                  <button
                    type="button"
                    disabled={busy !== null || isTransitioning}
                    className="h-7 px-3 text-[10px] font-mono font-semibold tracking-wider rounded border border-red-400/60 text-red-600 hover:bg-red-50 disabled:opacity-40 inline-flex items-center"
                  >
                    <Trash2 className="h-3 w-3 mr-1" />
                    DELETE
                  </button>
                </AlertDialogTrigger>
                <AlertDialogContent>
                  <AlertDialogHeader>
                    <AlertDialogTitle>Delete workspace?</AlertDialogTitle>
                    <AlertDialogDescription>
                      This permanently deletes <b>{ws.name}</b> and its
                      persistent volume. This cannot be undone.
                    </AlertDialogDescription>
                  </AlertDialogHeader>
                  <AlertDialogFooter>
                    <AlertDialogCancel>Cancel</AlertDialogCancel>
                    <AlertDialogAction
                      onClick={handleDelete}
                      className="bg-red-600 hover:bg-red-700"
                    >
                      Delete
                    </AlertDialogAction>
                  </AlertDialogFooter>
                </AlertDialogContent>
              </AlertDialog>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

function Cell({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <div className="text-neutral-400 tracking-widest">{label}</div>
      <div className="text-neutral-800 tabular-nums">{value}</div>
    </div>
  );
}
