"use client";

import { useState } from "react";
import { Lock, HardDrive } from "lucide-react";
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
import {
  deleteWorkspace,
  getWorkspaceOpenUrl,
  stopWorkspace,
} from "@/lib/api/compute";
import type { Workspace } from "@/types/compute";
import { WorkspaceFileBrowser } from "./workspace-file-browser";
import { WorkspaceLogsDialog } from "./workspace-logs-dialog";
import type { MetricSeries } from "./use-metrics-history";

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function formatCpu(millicores: number | null | undefined): string {
  if (millicores === null || millicores === undefined) return "—";
  if (millicores < 1) return "0m";
  if (millicores < 1000) return `${Math.round(millicores)}m`;
  return `${(millicores / 1000).toFixed(1)}c`;
}

function formatMemory(mib: number | null | undefined): string {
  if (mib === null || mib === undefined) return "—";
  if (mib < 1024) return `${Math.round(mib)} Mi`;
  return `${(mib / 1024).toFixed(1)} Gi`;
}

function formatDiskPair(
  usedMib: number | null | undefined,
  totalMib: number | null | undefined,
  requestedGb: number,
): string {
  const totalGb =
    totalMib && totalMib > 0
      ? totalMib / 1024
      : requestedGb;
  if (usedMib === null || usedMib === undefined) {
    return `${totalGb.toFixed(1)} GiB`;
  }
  const usedGb = usedMib / 1024;
  return `${usedGb.toFixed(1)} GiB/${totalGb.toFixed(1)} GiB`;
}

// Build an SVG path for a line + area given a value series.
function buildSparkPath(
  values: number[],
  width: number,
  height: number,
  max: number,
): { line: string; area: string } {
  if (values.length < 2) return { line: "", area: "" };
  const n = values.length;
  const toX = (i: number) => (i / (n - 1)) * width;
  const toY = (v: number) => {
    const clamped = Math.max(0, Math.min(max, v));
    return height - (clamped / max) * height;
  };
  const line = values
    .map((v, i) => `${i === 0 ? "M" : "L"}${toX(i).toFixed(2)},${toY(v).toFixed(2)}`)
    .join(" ");
  const area = `${line} L${width},${height} L0,${height} Z`;
  return { line, area };
}

function Sparkline({
  values,
  max,
}: {
  values: number[];
  max: number;
}) {
  const width = 120;
  const height = 14;
  const { line, area } = buildSparkPath(values, width, height, max || 1);
  return (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      preserveAspectRatio="none"
      className="w-full h-[14px]"
    >
      {area && (
        <path d={area} fill="currentColor" className="text-green-500/15" />
      )}
      {line && (
        <path
          d={line}
          fill="none"
          stroke="currentColor"
          strokeWidth="1.25"
          strokeLinecap="round"
          strokeLinejoin="round"
          className="text-green-600"
        />
      )}
    </svg>
  );
}

// ---------------------------------------------------------------------------
// Card
// ---------------------------------------------------------------------------

interface Props {
  workspace: Workspace;
  series?: MetricSeries;
  onChange: () => void;
}

export function RunningWorkspaceCard({ workspace: ws, series, onChange }: Props) {
  const [busy, setBusy] = useState<null | "stop" | "delete">(null);
  const [error, setError] = useState<string | null>(null);
  const [filesOpen, setFilesOpen] = useState(false);
  const [logsOpen, setLogsOpen] = useState(false);

  function openTerminalWindow() {
    // Open in a new tab. Name is keyed by workspace id so clicking TERM
    // again focuses the existing tab instead of opening a duplicate. No
    // features string — that's what keeps it a tab instead of a popup.
    window.open(
      `/workspaces/${ws.id}/terminal`,
      `catalyst-terminal-${ws.id}`,
    );
  }

  const canAdmin = ws.effective_access === "admin";
  const canEdit = canAdmin || ws.effective_access === "editor";

  async function handleStop() {
    setBusy("stop");
    setError(null);
    const r = await stopWorkspace(ws.id);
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

  async function handleOpen() {
    const r = await getWorkspaceOpenUrl(ws.id);
    const url = r.data?.url ?? ws.workspace_url!;
    window.open(url, "_blank", "noopener");
  }

  const cpuValues = series?.cpuMillicores ?? [];
  const memValues = series?.memoryMib ?? [];
  const latest = series?.latest ?? null;

  // Sparkline scales: CPU max = cpus * 1000 (millicores), mem max = memory_mb.
  const cpuMax = Math.max(ws.cpus * 1000, 1);
  const memMax = Math.max(ws.memory_mb, 1);

  const cpuDisplay = formatCpu(latest?.cpu_millicores);
  const memDisplay = formatMemory(latest?.memory_mib);
  const diskDisplay = formatDiskPair(
    latest?.disk_used_mib,
    latest?.disk_total_mib,
    ws.storage_gb,
  );

  return (
    <div className="relative border rounded-md bg-white text-black overflow-hidden">
      <div className="flex items-start gap-3 px-4 pt-3">
        {/* Green running dot */}
        <div className="pt-1.5">
          <span className="block h-2 w-2 rounded-full bg-green-500 shadow-[0_0_6px_rgba(34,197,94,0.8)]" />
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
          {(ws.package_name || ws.description) && (
            <div className="text-xs text-neutral-500 font-mono mt-0.5 truncate">
              {ws.description ?? ws.package_name}
            </div>
          )}
        </div>
        {/* Top-right: disk + lock */}
        <div className="flex items-center gap-1.5 text-[11px] text-neutral-600 font-mono shrink-0 pt-1">
          <HardDrive className="h-3 w-3 opacity-60" />
          <span>{diskDisplay}</span>
          <Lock
            className={`h-3 w-3 ml-1 ${
              ws.locked ? "text-neutral-700" : "text-neutral-300"
            }`}
          />
        </div>
      </div>

      {/* Actions row */}
      <div className="flex items-center gap-1 px-4 mt-2">
        <ActionBtn label="OPEN" onClick={handleOpen} primary />
        {canEdit && (
          <ActionBtn label="TERM" onClick={openTerminalWindow} />
        )}
        <ActionBtn label="FILES" onClick={() => setFilesOpen(true)} />
        {ws.ssh_nodeport && (
          <ActionBtn
            label="SSH"
            onClick={() =>
              alert(
                `ssh -p ${ws.ssh_nodeport} workspace@${
                  ws.ingress_host?.split(".").slice(-3).join(".") ?? "cluster"
                }`,
              )
            }
          />
        )}
        <ActionBtn label="LOGS" onClick={() => setLogsOpen(true)} />
        {canEdit && !ws.locked && (
          <ActionBtn
            label="STOP"
            onClick={handleStop}
            disabled={busy !== null}
          />
        )}
        {canAdmin && !ws.locked && (
          <AlertDialog>
            <AlertDialogTrigger asChild>
              <button
                type="button"
                disabled={busy !== null}
                className="h-6 px-2 text-[10px] font-mono font-semibold tracking-wider rounded border border-red-400/60 text-red-600 hover:bg-red-50 disabled:opacity-40"
              >
                KILL
              </button>
            </AlertDialogTrigger>
            <AlertDialogContent>
              <AlertDialogHeader>
                <AlertDialogTitle>Delete workspace?</AlertDialogTitle>
                <AlertDialogDescription>
                  This permanently deletes <b>{ws.name}</b> and its persistent
                  volume. This cannot be undone.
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

      {error && (
        <div className="px-4 mt-2 text-[11px] text-red-600 font-mono">{error}</div>
      )}

      {/* CPU / MEM rows */}
      <div className="px-4 pb-3 pt-3 space-y-1.5">
        <MetricRow
          label="CPU"
          value={cpuDisplay}
          values={cpuValues}
          max={cpuMax}
        />
        <MetricRow
          label="MEM"
          value={memDisplay}
          values={memValues}
          max={memMax}
        />
      </div>

      {/* Dialogs */}
      <WorkspaceFileBrowser
        workspaceId={ws.id}
        workspaceName={ws.name}
        open={filesOpen}
        onOpenChange={setFilesOpen}
      />
      <WorkspaceLogsDialog
        workspaceId={ws.id}
        workspaceName={ws.name}
        open={logsOpen}
        onOpenChange={setLogsOpen}
      />
    </div>
  );
}

// ---------------------------------------------------------------------------
// Internal pieces
// ---------------------------------------------------------------------------

function ActionBtn({
  label,
  onClick,
  primary,
  disabled,
}: {
  label: string;
  onClick: () => void;
  primary?: boolean;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      className={`h-6 px-2 text-[10px] font-mono font-semibold tracking-wider rounded border disabled:opacity-40 ${
        primary
          ? "border-black/60 bg-black/5 hover:bg-black/10 text-black"
          : "border-neutral-300 text-neutral-700 hover:bg-neutral-100"
      }`}
    >
      {label}
    </button>
  );
}

function MetricRow({
  label,
  value,
  values,
  max,
}: {
  label: string;
  value: string;
  values: number[];
  max: number;
}) {
  return (
    <div className="grid grid-cols-[44px_56px_1fr] items-center gap-2 text-[11px] font-mono">
      <div className="text-neutral-500 tracking-widest">{label}</div>
      <div className="text-neutral-900 tabular-nums">{value}</div>
      <Sparkline values={values} max={max} />
    </div>
  );
}
