"use client";

import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import type { WorkspaceStatus } from "@/types/compute";

const STATUS_LABEL: Record<WorkspaceStatus, string> = {
  pending: "Pending",
  provisioning: "Provisioning",
  ready: "Ready",
  stopped: "Stopped",
  starting: "Starting",
  stopping: "Stopping",
  terminating: "Terminating",
  terminated: "Terminated",
  error: "Error",
};

const STATUS_CLASS: Record<WorkspaceStatus, string> = {
  ready: "bg-green-500/10 text-green-700 border-green-500/40 dark:text-green-400",
  provisioning:
    "bg-blue-500/10 text-blue-700 border-blue-500/40 dark:text-blue-400 animate-pulse",
  starting:
    "bg-blue-500/10 text-blue-700 border-blue-500/40 dark:text-blue-400 animate-pulse",
  stopping:
    "bg-amber-500/10 text-amber-700 border-amber-500/40 dark:text-amber-400",
  terminating:
    "bg-red-500/10 text-red-700 border-red-500/40 dark:text-red-400",
  pending: "bg-muted text-muted-foreground",
  stopped: "bg-muted text-muted-foreground",
  terminated: "bg-muted text-muted-foreground line-through",
  error: "bg-red-500/10 text-red-700 border-red-500/40 dark:text-red-400",
};

// Map backend provision_phase codes to a friendly label. Codes are
// produced by core/compute/provisioner.py::_derive_provision_phase.
const PHASE_LABEL: Record<string, string> = {
  scheduling: "Scheduling pod",
  pulling: "Provisioning the container",
  installing_packages: "Installing the libraries",
  cloning_repo: "Cloning the repo",
  starting: "Starting",
};

function humanizePhase(phase: string): string {
  if (PHASE_LABEL[phase]) return PHASE_LABEL[phase];
  // Fallback: snake_case → Sentence case so unknown codes don't look raw.
  return phase
    .replace(/_/g, " ")
    .replace(/^./, (c) => c.toUpperCase());
}

interface Props {
  status: WorkspaceStatus;
  phase?: string | null;
  className?: string;
}

export function WorkspaceStatusBadge({ status, phase, className }: Props) {
  // When the workspace is actively provisioning/starting and we have a
  // finer-grained phase, show that as the headline instead of the generic
  // "Provisioning" so users can see it make progress.
  let label: string;
  if (
    phase &&
    (status === "provisioning" ||
      status === "starting" ||
      status === "pending")
  ) {
    label = humanizePhase(phase);
  } else {
    label = STATUS_LABEL[status];
  }
  return (
    <Badge variant="outline" className={cn(STATUS_CLASS[status], className)}>
      {label}
    </Badge>
  );
}
