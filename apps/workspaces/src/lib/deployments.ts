/** What the Deployments page says about a row (CAT-400). Pure, so that the
 * wording that matters (unknown is not unused, reported is not verified, what a
 * deletion loses) is tested without a browser. */

import type {
  AccessTier, DeployHistoryEntry, DeployOrigin, DeploymentRow, DeploymentStatus, RuntimeDeploys,
} from "./api";
import type { StatusDotStatus } from "@catalyst/ui";
import { DEPLOYMENT_STATUS_STYLE, servingExternalBase } from "./serving";
import { WORKLOAD_STATE_STYLE, workloadState } from "./workload";

export const NOT_RECORDED = "not recorded";

export interface Health { label: string; tone: StatusDotStatus; pulse: boolean; detail: string; }

export function healthOf(row: DeploymentRow): Health {
  const detail = row.status_message;
  if (row.kind === "model") {
    const s = DEPLOYMENT_STATUS_STYLE[row.status as DeploymentStatus];
    return s ? { label: s.label, tone: s.tone, pulse: s.pulse, detail }
      : { label: row.status, tone: "neutral", pulse: false, detail };
  }
  const s = WORKLOAD_STATE_STYLE[workloadState(row.status, row.status_message)];
  // The reconciler leaves "Degraded: ..." on a running app that restarts or fails its checks.
  if (row.status === "ready" && detail.startsWith("Degraded")) {
    return { label: "Degraded", tone: "warning", pulse: false, detail };
  }
  return { label: s.label, tone: s.tone, pulse: s.pulse, detail };
}

const ACCESS_LABEL: Record<AccessTier, string> = {
  private: "Private (owner)",
  workspace: "Workspace members",
  authenticated: "Anyone signed in",
  public: "Public",
};
export const accessLabel = (access: AccessTier): string => ACCESS_LABEL[access] ?? access;

/** The levels the owner can choose. A public model is switched on its own page,
 * where the consequences are confirmed. */
export const accessChoices = (row: DeploymentRow): AccessTier[] =>
  row.kind === "application" ? ["private", "workspace", "authenticated", "public"]
    : row.access === "public" ? [] : ["private", "workspace"];

export function urlOf(row: DeploymentRow): string | null {
  if (row.kind === "application") return row.url ?? null;
  return row.workspace && row.project && row.slug
    ? servingExternalBase(row.workspace, row.project, row.slug) : null;
}

export function resourcesLabel(row: DeploymentRow): string {
  const parts = [
    row.cpus != null ? `${row.cpus} vCPU` : null,
    row.memory_mb != null ? `${+(row.memory_mb / 1024).toFixed(1)} GiB` : null,
    row.storage_gb ? `${row.storage_gb} GiB disk` : null,
  ].filter(Boolean);
  return parts.join(" · ") || "unknown";
}

const day = (iso: string) => iso.slice(0, 10);

export function useLabel(row: DeploymentRow): string {
  const { state, last_used_at: used, known_since: since, days } = row.use;
  if (state === "unused") return used ? `Unused since ${day(used)}` : `Unused for ${days} days`;
  if (used) return `Last used ${day(used)}`;
  if (state === "active") return `New or changed in the last ${days} days`;
  return since ? `Unknown (recorded since ${day(since)})` : "Unknown (not recorded)";
}

export type KindFilter = "all" | "application" | "model";
export interface Filter { kind: KindFilter; query: string; unusedPrivate: boolean; }

/** Only what is known to be unused: an unknown is never offered for removal here. */
export const isUnusedPrivate = (row: DeploymentRow): boolean =>
  row.access === "private" && row.use.state === "unused";

export const unknownPrivate = (rows: DeploymentRow[]): number =>
  rows.filter((r) => r.access === "private" && r.use.state === "unknown").length;

export function filterRows(rows: DeploymentRow[], { kind, query, unusedPrivate }: Filter): DeploymentRow[] {
  const q = query.trim().toLowerCase();
  return rows.filter((r) =>
    (kind === "all" || r.kind === kind)
    && (!unusedPrivate || isUnusedPrivate(r))
    && (!q || [r.name, r.slug, r.workspace, r.project, r.owner_name]
      .some((v) => v?.toLowerCase().includes(q))));
}

export const can = (row: DeploymentRow, action: string): boolean => row.actions.includes(action);

/** How the caller signed in: the one part of an origin the platform established. */
export function connectionLabel(connection?: string | null): string | null {
  if (!connection) return null;
  if (connection.startsWith("mcp:")) return "MCP sign-in";
  return { session: "signed-in session", api_key: "API key", app_key: "application key" }[connection]
    ?? connection;
}

/** The applications in `rows` seen calling this model. */
export const callersOf = (row: DeploymentRow, rows: DeploymentRow[]): DeploymentRow[] =>
  rows.filter((r) => r.calls?.some((c) => c.deployment_id === row.id));

/** What a deletion loses, for the confirmation. */
export function lossOf(row: DeploymentRow, rows: DeploymentRow[]): string {
  if (row.kind === "application") {
    return "The application stops at once and its address stops working. Files on its volume, "
      + "with any uncommitted changes, are kept for a limited time (48 hours by default) and then "
      + "deleted for good. The code in the project's repository is not touched. Work it does in the "
      + "background, and calls from inside the cluster, are not counted as use.";
  }
  const callers = callersOf(row, rows).map((r) => r.name);
  return "The endpoint stops serving immediately and its keys stop working. "
    + "Registered versions are kept."
    + (callers.length ? ` Applications that call it: ${callers.join(", ")}.` : "");
}

export interface DeployEntry extends DeployOrigin {
  key: string; what: string; status: string; at: string;
  commit: string | null; version: number | null; person: string | null; message: string | null;
}

const originOf = (o: DeployOrigin): DeployOrigin =>
  ({ client: o.client, agent: o.agent, conversation: o.conversation, connection: o.connection });

/** The commit a rollback goes back to: the last one before the current that is not known to have
 * failed to start. */
export function rollbackTarget(d: RuntimeDeploys): string | null {
  const ended = (sha: string, status: string) => (d.attempts ?? []).some((a) =>
    a.commit_sha === sha && a.status === status);
  return d.deploys.slice(1).find((r) => r.sha !== d.deploys[0].sha
    && (!ended(r.sha, "failed") || ended(r.sha, "succeeded")))?.sha ?? null;
}

/** Newest first; the creation of the application is its first deploy. */
export function applicationDeploys(d: RuntimeDeploys, createdAt: string): DeployEntry[] {
  const attempts = d.attempts ?? [];
  const entries: DeployEntry[] = attempts.map((a) => ({
    key: a.deploy_id, what: a.kind === "rollback" ? "Rolled back" : "Deployed", status: a.status,
    at: a.created_at, commit: a.commit_sha, version: null, person: a.requested_by_name ?? null,
    message: a.reason, ...originOf(a),
  }));
  entries.push({
    key: "created", what: "Created", status: "succeeded", at: createdAt,
    commit: d.deploys.find((r) => r.note === "provision")?.sha ?? null, version: null,
    person: d.created?.requested_by_name ?? null, message: null, ...originOf(d.created ?? {}),
  });
  return entries;
}

export const modelDeploys = (history: DeployHistoryEntry[]): DeployEntry[] =>
  history.map((h, i) => ({
    key: `${h.started_at}-${i}`,
    what: { deploy: "Deployed", promote: "Promoted", rollback: "Rolled back" }[h.action] ?? h.action,
    status: h.status, at: h.started_at, commit: h.commit ?? null, version: h.version ?? null,
    person: h.actor_name ?? null, message: h.message ?? null, ...originOf(h),
  }));
