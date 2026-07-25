"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  Activity, Bot, Braces, Database, ExternalLink, FileText, MoreHorizontal, Pause,
  Play, Rocket, Share2, Square, Trash2, UploadCloud, User as UserIcon,
} from "lucide-react";
import { StatusDot } from "@catalyst/ui";
import { GitBadge } from "@/components/git-badge";
import { WorkloadBand } from "@/components/workload-bands";
import { ageFrom } from "@/lib/age";
import { isRunning, sizeLabel, WORKLOAD_STATE_STYLE, type Workload } from "@/lib/workload";
import { sampleFor, type ProjectMetrics } from "@/lib/project-metrics";

/** Everything a tile can do. One prop instead of a dozen callbacks. */
export interface WorkloadActions {
  connect: (w: Workload) => void;
  /** Un-hibernate — POST /runtimes/{id}/resume. */
  start: (w: Workload) => void;
  /** Un-pause — POST /runtimes/{id}/unpause (Phase 1c). */
  unpause: (w: Workload) => void;
  /** Freeze — POST /runtimes/{id}/pause (Phase 1c). */
  pause: (w: Workload) => void;
  /** Hibernate — POST /runtimes/{id}/hibernate. The PV survives. */
  stop: (w: Workload) => void;
  logs: (w: Workload) => void;
  metrics: (w: Workload) => void;
  env: (w: Workload) => void;
  lake: (w: Workload) => void;
  share: (w: Workload) => void;
  manage: (w: Workload) => void;
  console: (w: Workload) => void;
  publish: (w: Workload) => void;
  remove: (w: Workload) => void;
}

/**
 * One Workload, one frame (spec e9523fa8 D9–D10).
 *
 * Replaces a row that ended in up to twelve equal-weight 16px icon buttons,
 * where Connect was the ninth and looked exactly like copy-share-link. Here
 * there is one filled primary button in a fixed position, fixed transport, and
 * everything else behind the overflow menu. Only the body band varies.
 *
 * The frame does NOT change shape per viewer: on someone else's Workload the
 * mutations render disabled with a tooltip rather than disappearing.
 */
export function WorkloadTile({ workload, metrics, actions, star, pause }: {
  workload: Workload;
  metrics: ProjectMetrics;
  actions: WorkloadActions;
  /** Star toggle, wired in P1b.2. */
  star?: ReactNode;
  /** Platform pause policy + whether this Container survives SIGSTOP (D12). */
  pause?: { enabled: boolean; maxMinutes: number; containerSupports: boolean };
}) {
  const w = workload;
  const style = WORKLOAD_STATE_STYLE[w.state];
  const shared = !w.mine;
  const sharedNote = `Provisioned by ${w.ownerName || "another member"}`;

  const primary = primaryAction(w, actions);
  const pauseEnabled = pause?.enabled ?? false;
  const containerSupportsPause = pause?.containerSupports ?? true;
  const canPause = pauseEnabled && containerSupportsPause
    && w.type === "development" && w.state === "running";
  const pauseNote = !pauseEnabled ? "Pause is not enabled on this platform"
    : w.type !== "development" ? "Pause applies to Development Workloads only"
    : !containerSupportsPause ? "This Container does not support pause"
    : w.state !== "running" ? "Only a running Workload can be paused"
    : "Freeze the process — memory is held, resumes instantly";
  const canStop = isRunning(w) && w.state !== "provisioning";

  return (
    <div className="relative flex flex-col min-h-[240px] rounded-lg border bg-card overflow-hidden">
      {/* Status rail: state readable from peripheral vision, never colour alone. */}
      <span aria-hidden
        className={`absolute left-0 top-0 bottom-0 w-[3px] ${style.rail} ${style.pulse ? "animate-pulse" : ""}`} />

      <div className="flex-1 p-3 pl-4 space-y-2">
        <div className="flex items-start gap-2">
          <span className="flex items-center gap-1.5 text-xs shrink-0">
            <StatusDot status={style.tone} pulse={style.pulse} label={style.label} />
            <span className="text-muted-foreground">{style.label}</span>
          </span>
          <span className="font-medium truncate" title={w.name}>{w.name}</span>
          <span className="ml-auto shrink-0">{star}</span>
        </div>

        <div className="text-xs text-muted-foreground truncate">
          {w.container || "—"}
          {w.packageName && <> · {w.packageName}</>}
          {sizeLabel(w) && <> · {sizeLabel(w)}</>}
        </div>

        <WorkloadBand workload={w} metrics={sampleFor(metrics, w.id)}
          pauseMaxMinutes={pause?.maxMinutes ?? 0} onLogs={() => actions.logs(w)} />
      </div>

      <div className="px-3 pl-4 pb-2 flex items-center gap-2 text-xs text-muted-foreground">
        {w.createdAt && <span title={w.createdAt}>up {ageFrom(w.createdAt)}</span>}
        <span>·</span>
        {shared ? (
          <span className="flex items-center gap-1" title={sharedNote}>
            <UserIcon className="h-3 w-3" /> {w.ownerName || "teammate"}
          </span>
        ) : <span>you</span>}
        {w.state === "running" && w.mine && <GitBadge id={w.id} />}
      </div>

      {/* Footer: identical geometry on every tile and in every state. */}
      <div className="border-t px-3 pl-4 py-2 flex items-center gap-2">
        <button onClick={primary.onClick} disabled={primary.disabled || (shared && primary.mutates)}
          title={shared && primary.mutates ? sharedNote : primary.label}
          className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90 disabled:opacity-50">
          {primary.icon} {primary.label}
        </button>

        <div className="ml-auto flex items-center gap-1">
          <IconButton icon={<Pause className="h-4 w-4" />}
            label={w.state === "paused" ? "Resume from pause" : "Pause"}
            title={shared ? sharedNote : pauseNote}
            disabled={shared || (!canPause && w.state !== "paused")}
            onClick={() => (w.state === "paused" ? actions.unpause(w) : actions.pause(w))} />
          <IconButton icon={<Square className="h-4 w-4" />} label="Stop"
            title={shared ? sharedNote
              : canStop ? "Hibernate — the volume is kept" : "Already stopped"}
            disabled={shared || !canStop}
            onClick={() => actions.stop(w)} />
          <OverflowMenu workload={w} actions={actions} shared={shared} sharedNote={sharedNote} />
        </div>
      </div>
    </div>
  );
}

interface Primary {
  label: string; icon: ReactNode; onClick: () => void; disabled: boolean; mutates: boolean;
}

/** The single primary action, chosen by state — always in the same pixel. */
function primaryAction(w: Workload, a: WorkloadActions): Primary {
  switch (w.state) {
    case "running":
      return { label: "Connect", icon: <ExternalLink className="h-4 w-4" />,
        onClick: () => a.connect(w), disabled: false, mutates: false };
    case "paused":
      return { label: "Resume", icon: <Play className="h-4 w-4" />,
        onClick: () => a.unpause(w), disabled: false, mutates: true };
    case "provisioning":
    case "starting":
      return { label: "Starting…", icon: <Play className="h-4 w-4" />,
        onClick: () => {}, disabled: true, mutates: false };
    case "stopping":
      return { label: "Stopping…", icon: <Play className="h-4 w-4" />,
        onClick: () => {}, disabled: true, mutates: false };
    default: // stopped · hibernated · error
      return { label: "Start", icon: <Play className="h-4 w-4" />,
        onClick: () => a.start(w), disabled: false, mutates: true };
  }
}

function IconButton({ icon, label, title, disabled, onClick }: {
  icon: ReactNode; label: string; title: string; disabled: boolean; onClick: () => void;
}) {
  return (
    <button onClick={onClick} disabled={disabled} title={title} aria-label={label}
      className="p-1.5 rounded hover:bg-secondary disabled:opacity-40 disabled:hover:bg-transparent disabled:cursor-not-allowed">
      {icon}
    </button>
  );
}

/** Everything that is not the primary action or transport. Delete last. */
function OverflowMenu({ workload: w, actions: a, shared, sharedNote }: {
  workload: Workload; actions: WorkloadActions; shared: boolean; sharedNote: string;
}) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", away);
      document.removeEventListener("keydown", esc);
    };
  }, [open]);

  const running = w.state === "running";
  const items: {
    key: string; label: string; icon: ReactNode; onClick: () => void;
    show: boolean; disabled?: boolean; note?: string;
  }[] = [
    { key: "env", label: "Environment variables", icon: <Braces className="h-4 w-4" />,
      onClick: () => a.env(w), show: running },
    { key: "lake", label: "Lake access", icon: <Database className="h-4 w-4" />,
      onClick: () => a.lake(w), show: true },
    { key: "logs", label: "Logs", icon: <FileText className="h-4 w-4" />,
      onClick: () => a.logs(w), show: true },
    { key: "metrics", label: "Metrics", icon: <Activity className="h-4 w-4" />,
      onClick: () => a.metrics(w), show: running },
    { key: "share", label: "Copy share link", icon: <Share2 className="h-4 w-4" />,
      onClick: () => a.share(w), show: running },
    { key: "manage", label: "Manage app", icon: <Rocket className="h-4 w-4" />,
      onClick: () => a.manage(w), show: w.type === "application",
      disabled: shared, note: sharedNote },
    { key: "console", label: "Agent console", icon: <Bot className="h-4 w-4" />,
      onClick: () => a.console(w), show: w.type === "agent",
      disabled: shared, note: sharedNote },
    { key: "publish", label: "Publish as an Application", icon: <UploadCloud className="h-4 w-4" />,
      onClick: () => a.publish(w), show: w.type !== "application" && running,
      disabled: shared, note: sharedNote },
  ].filter((i) => i.show);

  return (
    <div className="relative" ref={box}>
      <IconButton icon={<MoreHorizontal className="h-4 w-4" />} label="More actions"
        title="More actions" disabled={false} onClick={() => setOpen(!open)} />
      {open && (
        <div role="menu"
          className="absolute right-0 bottom-full mb-1 z-20 w-56 rounded-md border bg-card shadow-lg py-1">
          {items.map((i) => (
            <button key={i.key} role="menuitem" disabled={i.disabled}
              title={i.disabled ? i.note : undefined}
              onClick={() => { setOpen(false); i.onClick(); }}
              className="w-full flex items-center gap-2 px-3 py-1.5 text-sm text-left hover:bg-secondary disabled:opacity-40 disabled:hover:bg-transparent disabled:cursor-not-allowed">
              {i.icon} {i.label}
            </button>
          ))}
          <div className="my-1 border-t" />
          <button role="menuitem" disabled={shared}
            title={shared ? sharedNote : undefined}
            onClick={() => { setOpen(false); a.remove(w); }}
            className="w-full flex items-center gap-2 px-3 py-1.5 text-sm text-left text-status-error hover:bg-status-error/10 disabled:opacity-40 disabled:hover:bg-transparent disabled:cursor-not-allowed">
            <Trash2 className="h-4 w-4" /> Delete
          </button>
        </div>
      )}
    </div>
  );
}
