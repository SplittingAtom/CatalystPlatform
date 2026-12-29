"use client";

import { type ReactNode } from "react";
import {
  Activity, Bot, Braces, Database, ExternalLink, FileText, KeyRound, Play,
  Rocket, Share2, Square, SquareTerminal, Trash2, UploadCloud,
  User as UserIcon,
} from "lucide-react";
import { Card, CardContent, CardFooter, StatusDot, Tooltip } from "@catalyst/ui";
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
  /** Shell session in the Workload's pod (running only). */
  terminal: (w: Workload) => void;
  /** SSH / VS Code Remote-SSH connect info (running development only). */
  ssh: (w: Workload) => void;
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
 * One filled primary button in a fixed position (icon-only while Connect),
 * with every secondary action inline as an icon button along the footer.
 * Only the body band varies.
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
  const canStop = isRunning(w) && w.state !== "provisioning";

  return (
    <Card className="relative min-h-[240px] overflow-hidden py-4 gap-3">
      {/* Status rail: state readable from peripheral vision, never colour alone. */}
      <span aria-hidden
        className={`absolute left-0 top-0 bottom-0 w-[3px] ${style.rail} ${style.pulse ? "animate-pulse" : ""}`} />

      <CardContent className="flex-1 px-4 pl-5 space-y-2">
        <div className="flex items-start gap-2">
          <Tooltip label={style.label} align="left" side="bottom">
            <span className="flex items-center text-xs shrink-0 py-1">
              <StatusDot status={style.tone} pulse={style.pulse} label={style.label} />
            </span>
          </Tooltip>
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
      </CardContent>

      <CardContent className="px-4 pl-5 flex items-center gap-2 text-xs text-muted-foreground">
        {w.createdAt && <span title={w.createdAt}>up {ageFrom(w.createdAt)}</span>}
        <span>·</span>
        {shared ? (
          <span className="flex items-center gap-1" title={sharedNote}>
            <UserIcon className="h-3 w-3" /> {w.ownerName || "teammate"}
          </span>
        ) : <span>you</span>}
        {w.state === "running" && w.mine && <GitBadge id={w.id} />}
      </CardContent>

      {/* Footer: identical geometry on every tile and in every state. */}
      <CardFooter className="border-t px-4 pl-5 pt-3 gap-2">
        <Tooltip label={shared && primary.mutates ? sharedNote : primary.label} align="left">
          <button onClick={primary.onClick} disabled={primary.disabled || (shared && primary.mutates)}
            aria-label={primary.label}
            className={`inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground py-1.5 text-sm font-medium hover:opacity-90 disabled:opacity-50 ${primary.iconOnly ? "px-2" : "px-3"}`}>
            {primary.icon}{!primary.iconOnly && primary.label}
          </button>
        </Tooltip>

        <div className="ml-auto flex items-center gap-0.5">
          <IconButton icon={<Square className="h-4 w-4" />} label="Stop"
            title={shared ? sharedNote
              : canStop ? "Hibernate — the volume is kept" : "Already stopped"}
            disabled={shared || !canStop}
            onClick={() => actions.stop(w)} />
          <TileActionIcons workload={w} actions={actions} shared={shared} sharedNote={sharedNote} />
        </div>
      </CardFooter>
    </Card>
  );
}

interface Primary {
  label: string; icon: ReactNode; onClick: () => void; disabled: boolean; mutates: boolean;
  /** Compact button: the label only shows as tooltip/aria-label. */
  iconOnly?: boolean;
}

/** The single primary action, chosen by state — always in the same pixel. */
function primaryAction(w: Workload, a: WorkloadActions): Primary {
  switch (w.state) {
    case "running":
      return { label: "Connect", icon: <ExternalLink className="h-4 w-4" />,
        onClick: () => a.connect(w), disabled: false, mutates: false, iconOnly: true };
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
    <Tooltip label={title} align="right">
      <button onClick={onClick} disabled={disabled} aria-label={label}
        className="p-1.5 rounded hover:bg-secondary disabled:opacity-40 disabled:hover:bg-transparent disabled:cursor-not-allowed">
        {icon}
      </button>
    </Tooltip>
  );
}

/** Everything that is not the primary action or transport, inline. Delete last. */
function TileActionIcons({ workload: w, actions: a, shared, sharedNote }: {
  workload: Workload; actions: WorkloadActions; shared: boolean; sharedNote: string;
}) {
  const running = w.state === "running";
  const items: {
    key: string; label: string; icon: ReactNode; onClick: () => void;
    show: boolean; disabled?: boolean; note?: string;
  }[] = [
    { key: "terminal", label: "Terminal", icon: <SquareTerminal className="h-4 w-4" />,
      onClick: () => a.terminal(w), show: running,
      disabled: shared, note: sharedNote },
    // Not disabled for shared editors — the modal explains that only the
    // owner's keys are authorized (compute enforces editor access).
    { key: "ssh", label: "SSH / VS Code", icon: <KeyRound className="h-4 w-4" />,
      onClick: () => a.ssh(w), show: running && w.type === "development" },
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
    <>
      {items.map((i) => (
        <IconButton key={i.key} icon={i.icon} label={i.label}
          title={i.disabled ? (i.note ?? i.label) : i.label}
          disabled={!!i.disabled} onClick={i.onClick} />
      ))}
      <Tooltip label={shared ? sharedNote : "Delete"} align="right">
        <button onClick={() => a.remove(w)} disabled={shared} aria-label="Delete"
          className="p-1.5 rounded text-status-error hover:bg-status-error/10 disabled:opacity-40 disabled:hover:bg-transparent disabled:cursor-not-allowed">
          <Trash2 className="h-4 w-4" />
        </button>
      </Tooltip>
    </>
  );
}
