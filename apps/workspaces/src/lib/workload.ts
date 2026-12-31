/**
 * The Workload type layer (spec e9523fa8 D2).
 *
 * This is the ONE place the portal maps the compute service's runtime DTO onto
 * the concept users see. "Workload" is a **UI label**: `/api/v1/runtimes`, the
 * `compute.runtime.*` events, the `runtime-id` k8s labels and the status enum
 * are all deliberately unchanged, so a future platform-wide rename only has to
 * move this file rather than chase strings through every component.
 *
 * Components import `Workload` and never the raw DTO.
 */

import type { RuntimeDTO, RuntimeType } from "./api";
import type { StatusDotStatus } from "@catalyst/ui";

/** The Runtime types the portal shows. */
export type WorkloadType = RuntimeType;

/** The three type cards. The first two provision runtimes; "model" hands off
 * to the Deploy Model wizard (Deployed Models live in the serving registry,
 * not in `/runtimes`). */
export const WORKLOAD_TYPES: {
  id: WorkloadType; label: string; available: boolean; blurb: string;
}[] = [
  { id: "development", label: "Development", available: true,
    blurb: "Interactive dev environments — notebooks and editors." },
  { id: "application", label: "Application", available: true,
    blurb: "Deploy a repo (or third-party app) served at its own subdomain." },
  { id: "model", label: "Model", available: true,
    blurb: "Deploy a trained ML model as a versioned REST endpoint — keys, promote, rollback." },
];

export const WORKLOAD_TYPE_LABEL: Record<WorkloadType, string> =
  Object.fromEntries(WORKLOAD_TYPES.map((t) => [t.id, t.label])) as Record<WorkloadType, string>;

/**
 * Display state. Derived from the API status enum — never sent to the server.
 *
 * `hibernated` has no enum value of its own: the reaper stops the workload and
 * leaves an idle note in `status_message`, so hibernation is `stopped` plus
 * that hint. `paused` IS a real enum value (the single addition in Phase 1c).
 */
export type WorkloadState =
  | "provisioning" | "starting" | "running" | "paused"
  | "hibernated" | "stopping" | "stopped" | "error";

/** Substring the idle reaper leaves in `status_message` when it hibernates. */
const IDLE_HINT = "idle";

export function workloadState(status: string, statusMessage?: string | null): WorkloadState {
  switch (status) {
    case "pending":
    case "provisioning":
      return "provisioning";
    case "starting":
      return "starting";
    case "ready":
      return "running";
    case "paused":
      return "paused";
    case "stopped":
      return (statusMessage ?? "").toLowerCase().includes(IDLE_HINT) ? "hibernated" : "stopped";
    case "stopping":
    case "terminating":
    case "terminated":
      return "stopping";
    default:
      return "error";
  }
}

export interface WorkloadStateStyle {
  label: string;
  /** Semantic role for the status dot. */
  tone: StatusDotStatus;
  /** Semantic role for the tile's left status rail — no bespoke hex. */
  rail: string;
  /** Animate the dot + rail to signal an in-flight transition. */
  pulse: boolean;
}

export const WORKLOAD_STATE_STYLE: Record<WorkloadState, WorkloadStateStyle> = {
  provisioning: { label: "Provisioning", tone: "info", rail: "bg-primary", pulse: true },
  starting: { label: "Starting", tone: "info", rail: "bg-primary", pulse: true },
  running: { label: "Running", tone: "success", rail: "bg-status-success", pulse: false },
  paused: { label: "Paused", tone: "warning", rail: "bg-status-warning", pulse: false },
  hibernated: { label: "Hibernated", tone: "neutral", rail: "bg-muted-foreground", pulse: false },
  stopping: { label: "Stopping", tone: "neutral", rail: "bg-muted-foreground", pulse: true },
  stopped: { label: "Stopped", tone: "neutral", rail: "bg-muted-foreground", pulse: false },
  error: { label: "Error", tone: "error", rail: "bg-status-error", pulse: false },
};

/**
 * States that occupy cluster resources — what the tab badges count as
 * "running" and what the 3-running cap charges for. `paused` counts: it
 * releases CPU but still holds its RAM.
 */
const RUNNING_STATES: ReadonlySet<WorkloadState> =
  new Set<WorkloadState>(["provisioning", "starting", "running", "paused"]);

export const isRunning = (w: Workload): boolean => RUNNING_STATES.has(w.state);

/** A provisioned unit of compute in a Project. */
export interface Workload {
  id: string;
  slug: string;
  name: string;
  type: WorkloadType;
  /** Display state. */
  state: WorkloadState;
  /** Raw API status — kept so lifecycle calls and debugging stay truthful. */
  status: string;
  statusMessage: string | null;
  container: string;
  containerId: string | null;
  cpus: number | null;
  memoryMb: number | null;
  storageGb: number | null;
  subdomain: string | null;
  accessTier: string | null;
  packageName: string | null;
  createdAt: string | null;
  ownerName: string | null;
  /** "{workspace}/{project}" the Runtime belongs to, when known. */
  projectRef: string | null;
  /** When the current pause started — the tile counts down from it. */
  pausedAt: string | null;
  /** False when another member provisioned it — mutations are disabled. */
  mine: boolean;
  /** Application process config (Run-from-repo / foundry.yaml / container). */
  appCommand: string | null;
  appPort: number | null;
  appHealthPath: string | null;
  /** Where the process config came from: foundry_yaml | panel | container. */
  configSource: string | null;
  /** NodePort exposing sshd (development type only; null until first READY). */
  sshNodeport: number | null;
}

export function toWorkload(dto: RuntimeDTO): Workload {
  return {
    id: dto.id,
    slug: dto.slug,
    name: dto.name,
    type: dto.type ?? "development",
    state: workloadState(dto.status, dto.status_message),
    status: dto.status,
    statusMessage: dto.status_message ?? null,
    container: dto.container ?? "",
    containerId: dto.container_id ?? null,
    cpus: dto.cpus ?? null,
    memoryMb: dto.memory_mb ?? null,
    storageGb: dto.storage_gb ?? null,
    subdomain: dto.subdomain ?? null,
    accessTier: dto.access_tier ?? null,
    packageName: dto.package ?? null,
    createdAt: dto.created_at ?? null,
    ownerName: dto.owner_name ?? null,
    projectRef: dto.project_ref ?? null,
    pausedAt: dto.paused_at ?? null,
    mine: dto.mine !== false,
    appCommand: dto.app_command ?? null,
    appPort: dto.app_port ?? null,
    appHealthPath: dto.app_health_path ?? null,
    configSource: dto.config_source ?? null,
    sshNodeport: dto.ssh_nodeport ?? null,
  };
}

export const toWorkloads = (rows: RuntimeDTO[]): Workload[] =>
  rows.map(toWorkload);

/** Does the Workload belong to this Project? By the stored reference: names say
 *  the same, but `foo` begins `foobar`. Git names ignore case. Containers of
 *  served models are counted on the Deployments page. */
export const inProject = (w: Workload, workspace: string, project: string): boolean =>
  w.type !== "model" && w.projectRef?.toLowerCase() === `${workspace}/${project}`.toLowerCase();

/** Split a "{workspace}/{project}" ref into its parts, or nulls if absent. */
export function splitProjectRef(ref: string | null | undefined):
  { workspace: string | null; project: string | null } {
  if (!ref || !ref.includes("/")) return { workspace: ref || null, project: null };
  const [workspace, ...rest] = ref.split("/");
  return { workspace, project: rest.join("/") || null };
}

/** `2 vCPU · 8 GiB`, or "" when the size is unknown. */
export function sizeLabel(w: Workload): string {
  if (w.cpus == null && w.memoryMb == null) return "";
  const gib = w.memoryMb != null ? Math.round(w.memoryMb / 1024) : null;
  return [w.cpus != null ? `${w.cpus} vCPU` : null, gib != null ? `${gib} GiB` : null]
    .filter(Boolean).join(" · ");
}

/** Public URL of an Application workload, or null for other types. */
export function appUrl(w: Workload): string | null {
  return w.type === "application" && w.subdomain
    ? `https://${w.subdomain}.app.foundry.atom.splittingatom.io`
    : null;
}
