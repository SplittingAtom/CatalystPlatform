import { ApiError, authedBffFetch, bff } from "./session";

export interface Capacity {
  nodes: { ready: number; total: number };
  cpu: { used: number; total: number; unit: string; percent: number };
  memory: { used: number; total: number; unit: string; percent: number };
  volumes: { count: number; provisioned_gib: number };
}

export interface Workspace {
  name: string;
}

export interface Project {
  name: string;
  full_name?: string;
  private?: boolean;
}

export const getCapacity = () => bff<Capacity>("/capacity");
export const getWorkspaces = () => bff<Workspace[]>("/workspaces");
export const getProjects = (org: string) =>
  bff<Project[]>(`/workspaces/${encodeURIComponent(org)}/projects`);

export const createWorkspace = (name: string) =>
  bff<{ org: string }>("/workspaces", {
    method: "POST",
    body: JSON.stringify({ name }),
  });

export const createProject = (org: string, name: string) =>
  bff<Project>(`/workspaces/${encodeURIComponent(org)}/projects`, {
    method: "POST",
    body: JSON.stringify({ name }),
  });

// ── Project page: repo view + workloads ──

export interface TreeEntry { path: string; type: string; }

// Foundry Runtime types (spec 1f94d8b3). "development" (v1), "application"
// (v1.3), "agent" (v1.4, retired: the API can still return it, the portal
// does not show it — see lib/workload.ts). "model" is Model Serving: it is a TYPE TAB, not a
// provisionable runtime — Deployed Models live in the serving registry and
// never appear in `/runtimes` responses.
export type RuntimeType = "development" | "application" | "agent" | "model";

export interface Container {
  id: string; slug: string; name: string; image: string;
  supported_types?: RuntimeType[];
  /** False when the image's supervisor misbehaves under SIGSTOP (D12). */
  supports_pause?: boolean;
}
/**
 * Wire shape of a provisioned unit of compute as the `/runtimes` API returns
 * it. Components do NOT consume this directly — `lib/workload.ts` maps it to
 * the `Workload` type the UI is written against (spec e9523fa8 D2).
 */
export interface RuntimeDTO {
  id: string;
  slug: string;
  name: string;
  status: string;
  type?: RuntimeType;
  /** "{workspace}/{project}" — the Project this Runtime was provisioned from. */
  project_ref?: string | null;
  subdomain?: string | null;
  access_tier?: string | null;
  container?: string;
  container_id?: string;
  cpus?: number;
  memory_mb?: number;
  storage_gb?: number;
  created_at?: string | null;
  owner_id?: string;
  owner_name?: string | null;
  mine?: boolean;
  package?: string | null;
  status_message?: string | null;
  /** When the current pause started; null unless paused. */
  paused_at?: string | null;
  /** Application process config (Run-from-repo / foundry.yaml / container). */
  app_command?: string | null;
  app_port?: number | null;
  app_health_path?: string | null;
  /** Where the process config came from: foundry_yaml | panel | container. */
  config_source?: string | null;
  /** NodePort exposing the Runtime's sshd (development type only). */
  ssh_nodeport?: number | null;
}

const P = (owner: string, repo: string) =>
  `/projects/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}`;

export const getTree = (owner: string, repo: string, ref = "main") =>
  bff<{ sha: string; tree: TreeEntry[] }>(`${P(owner, repo)}/tree?ref=${ref}`);
export const getReadme = (owner: string, repo: string, ref = "main") =>
  bff<{ content: string; encoding: string }>(`${P(owner, repo)}/readme?ref=${ref}`);
export const getCommits = (owner: string, repo: string) =>
  bff<Array<{ sha: string; commit: { message: string } }>>(`${P(owner, repo)}/commits`);

export const getContainers = () => bff<Container[]>("/containers");

/**
 * Per-type running caps + the caller's current usage (spec e9523fa8 D5).
 * The New Workload dialog preflights against this so a limit is shown as a
 * disabled Create button with a reason, never as a failed POST. 0 = unlimited.
 */
export interface WorkloadQuota {
  unlimited: boolean;
  /** Partial: quota covers provisionable runtime types only — no "model" key
   * (Deployed Models are quota'd by the serving API, 429 on POST deployment). */
  limits: Partial<Record<RuntimeType, number>>;
  running: Partial<Record<RuntimeType, number>>;
  /** Platform pause policy — same question as quota: what may I do, at what cost. */
  pause: { enabled: boolean; max_minutes: number };
}
export const getWorkloadQuota = () => bff<WorkloadQuota>("/runtimes/quota");

export const getWorkloads = (owner: string, repo: string) =>
  bff<RuntimeDTO[]>(`${P(owner, repo)}/runtimes`);
export const provisionWorkload = (
  owner: string, repo: string,
  body: {
    container_id: string; type?: RuntimeType; label?: string; storage_gb?: number;
    cpus?: number; memory_mb?: number; package_id?: string;
    subdomain?: string; access_tier?: AccessTier;
    /** Run-from-repo apps: panel process config (foundry.yaml still wins). */
    app_command?: string; app_port?: number; app_health_path?: string;
  },
) => bff<RuntimeDTO>(`${P(owner, repo)}/runtimes`, { method: "POST", body: JSON.stringify(body) });
export const hibernateWorkload = (owner: string, repo: string, id: string) =>
  bff<RuntimeDTO>(`${P(owner, repo)}/runtimes/${id}/hibernate`, { method: "POST", body: "{}" });
export const resumeWorkload = (owner: string, repo: string, id: string) =>
  bff<RuntimeDTO>(`${P(owner, repo)}/runtimes/${id}/resume`, { method: "POST", body: "{}" });
export const deleteWorkload = (owner: string, repo: string, id: string) =>
  bff<void>(`${P(owner, repo)}/runtimes/${id}`, { method: "DELETE" });
export const connectUrl = (owner: string, repo: string, id: string) =>
  bff<{ url: string }>(`${P(owner, repo)}/runtimes/${id}/connect`);

// ── SSH access (development Runtimes) ──

/** Connection details for `ssh` / VS Code Remote-SSH, served by compute. */
export interface RuntimeSshInfo {
  host: string;
  port: number;
  user: string;
  ssh_command: string;
  /** Ready-to-paste ~/.ssh/config Host block. */
  ssh_config: string;
  /** Whether the CALLER has any registered workspace SSH keys. */
  has_keys: boolean;
  /** False for shared editors: only the owner's keys are authorized (v1). */
  keys_injected_for_owner: boolean;
}
export const getRuntimeSsh = (id: string) =>
  bff<RuntimeSshInfo>(`/runtimes/${id}/ssh`);

export interface WorkspaceSshKey {
  id: string;
  name: string;
  public_key: string;
  fingerprint: string;
  created_at: string | null;
}
export const listWorkspaceSshKeys = () =>
  bff<WorkspaceSshKey[]>("/me/workspace-ssh-keys");
export const addWorkspaceSshKey = (name: string, public_key: string) =>
  bff<WorkspaceSshKey>("/me/workspace-ssh-keys", {
    method: "POST",
    body: JSON.stringify({ name, public_key }),
  });
export const deleteWorkspaceSshKey = (id: string) =>
  bff<void>(`/me/workspace-ssh-keys/${id}`, { method: "DELETE" });

// ── File browser ──
export interface Branch { name: string; sha: string; }
export const getBranches = (owner: string, repo: string) =>
  bff<Branch[]>(`${P(owner, repo)}/branches`);
export const getFile = (owner: string, repo: string, path: string, ref = "main") =>
  bff<{ path: string; ref: string; content: string }>(
    `${P(owner, repo)}/file?path=${encodeURIComponent(path)}&ref=${encodeURIComponent(ref)}`);

// ── File editor (write) ──
export const writeFile = (
  owner: string, repo: string,
  body: { path: string; content: string; message?: string; branch?: string },
) => bff<{ path: string; created: boolean; commit_sha: string }>(
  `${P(owner, repo)}/file`, { method: "PUT", body: JSON.stringify(body) });

// ── Settings: members & collaborators ──
export interface CatalystUser { email: string; display_name: string; forge_username: string; }
export interface Member { username: string; full_name?: string; role: string; }
export interface Collaborator { username: string; full_name?: string; permission: string; }

export const getCatalystUsers = () => bff<CatalystUser[]>("/users");
export const getMembers = (org: string) => bff<Member[]>(`/workspaces/${encodeURIComponent(org)}/members`);
export const addMember = (org: string, email: string, role: string) =>
  bff<Member>(`/workspaces/${encodeURIComponent(org)}/members`, { method: "PUT", body: JSON.stringify({ email, role }) });
export const removeMember = (org: string, username: string) =>
  bff<void>(`/workspaces/${encodeURIComponent(org)}/members/${encodeURIComponent(username)}`, { method: "DELETE" });
export const getCollaborators = (owner: string, repo: string) =>
  bff<Collaborator[]>(`${P(owner, repo)}/collaborators`);
export const addCollaborator = (owner: string, repo: string, email: string, permission: string) =>
  bff<Collaborator>(`${P(owner, repo)}/collaborators`, { method: "PUT", body: JSON.stringify({ email, permission }) });
export const removeCollaborator = (owner: string, repo: string, username: string) =>
  bff<void>(`${P(owner, repo)}/collaborators/${encodeURIComponent(username)}`, { method: "DELETE" });

// ── Compute settings: containers (images), packages, storage ──
export interface Package { id: string; name: string; description?: string; requirements?: PackageReq[]; }
export interface Volume { instance: string; status: string; namespace: string; storage_gb: number; orphaned: boolean; owner_name?: string | null; mine?: boolean; id?: string; provisioned_at?: string | null; provisioned_by?: string | null; terminated_at?: string | null; reap_at?: string | null; locked?: boolean; project_ref?: string | null; }
export interface RuntimeImage {
  id: string; slug: string; name: string; image: string; status: string;
  supported_types?: RuntimeType[];
  description?: string | null;
  app_port?: number;
  source_type?: "builtin" | "imported" | "dockerfile";
  source_image?: string | null;
  has_dockerfile?: boolean;
  active_version_id?: string | null;
  active_version_number?: number | null;
  active_image_tag?: string | null;
  version_count?: number;
  created_at?: string;
  updated_at?: string;
}
export interface BuildStatus { id?: string; status?: string; logs?: string; image_tag?: string; version_number?: number; }
export interface ContainerVersion {
  id: string; runtime_id: string; status: string;
  version_number?: number | null; image_tag?: string | null;
  note?: string | null; started_at: string; finished_at?: string | null;
  is_active: boolean; deprecated_at?: string | null;
}

export const getPackages = () => bff<Package[]>("/packages");
export const getVolumes = () => bff<Volume[]>("/volumes");
export const getAdminContainers = () => bff<RuntimeImage[]>("/admin/containers");
export const importContainer = (body: { name: string; source_image: string; app_port?: number }) =>
  bff<RuntimeImage>("/admin/containers/import", { method: "POST", body: JSON.stringify(body) });
export const buildContainer = (body: { name: string; dockerfile: string; app_port?: number }) =>
  bff<RuntimeImage>("/admin/containers/build", { method: "POST", body: JSON.stringify(body) });
export const getBuildStatus = (id: string) => bff<BuildStatus>(`/admin/containers/${id}/build`);

// ── Container detail: versions, dockerfile, lifecycle (WS spec bff58c60) ──
const C = (id: string) => `/admin/containers/${encodeURIComponent(id)}`;

export const patchContainer = (id: string, body: { name?: string; description?: string; app_port?: number; status?: string }) =>
  bff<RuntimeImage>(C(id), { method: "PATCH", body: JSON.stringify(body) });
export const deleteContainer = (id: string) =>
  bff<void>(C(id), { method: "DELETE" });
export const getContainerVersions = (id: string) =>
  bff<ContainerVersion[]>(`${C(id)}/versions`);
export const activateContainerVersion = (id: string, buildId: string) =>
  bff<RuntimeImage>(`${C(id)}/versions/${buildId}/activate`, { method: "POST" });
export const rebuildContainerVersion = (id: string, buildId: string) =>
  bff<ContainerVersion>(`${C(id)}/versions/${buildId}/rebuild`, { method: "POST" });
export const deprecateContainerVersion = (id: string, buildId: string) =>
  bff<ContainerVersion>(`${C(id)}/versions/${buildId}/deprecate`, { method: "POST" });
export const restoreContainerVersion = (id: string, buildId: string) =>
  bff<ContainerVersion>(`${C(id)}/versions/${buildId}/restore`, { method: "POST" });
export const getContainerDockerfile = (id: string) =>
  bff<{ dockerfile: string }>(`${C(id)}/dockerfile`);
export const putContainerDockerfile = (id: string, body: { dockerfile: string; rebuild: boolean; note?: string }) =>
  bff<RuntimeImage>(`${C(id)}/dockerfile`, { method: "PUT", body: JSON.stringify(body) });
export const getContainerLogs = (id: string) =>
  bff<{ status: string; logs: string }>(`${C(id)}/logs`);
export const forkContainer = (id: string, body: { name: string; slug?: string; description?: string; app_port?: number }) =>
  bff<RuntimeImage>(`${C(id)}/fork`, { method: "POST", body: JSON.stringify(body) });

// ── Admin: Git (Forgejo fleet overview) ──
export interface GitProject {
  name: string; full_name?: string | null; private: boolean; empty: boolean;
  default_branch?: string | null;
  /** Repo disk usage as Forgejo reports it (KiB). */
  size_kb: number;
  /** Last push / content change. */
  updated_at?: string | null;
  created_at?: string | null;
  html_url?: string | null;
}
export interface GitWorkspace {
  name: string; description: string; repo_count: number;
  total_size_kb: number; projects: GitProject[];
}
export interface GitOverview {
  forgejo: {
    url: string; version?: string | null;
    org_count: number; repo_count: number; total_size_kb: number;
  };
  workspaces: GitWorkspace[];
}
export const getGitOverview = () => bff<GitOverview>("/admin/git/overview");

// ── Runtime metrics (named-query proxy) ──
export type MetricQuery =
  | "runtime_cpu" | "runtime_memory" | "runtime_network" | "runtime_pv_usage";
export type MetricWindow = "1h" | "24h" | "7d";
export interface MetricSeries {
  query: string; window: string; unit: string; series: [number, number][];
}
export interface WorkspaceRollup {
  query: string; runtime_count: number; cpu_cores: number; memory_bytes: number;
  quota: { cpu_cores: number; memory_bytes: number };
  top_runtimes: { namespace: string; cpu_cores: number }[];
}
export const getRuntimeSeries = (id: string, query: MetricQuery | AppMetricQuery, window: MetricWindow = "1h") =>
  bff<MetricSeries>(`/runtimes/${id}/metrics/series?query=${query}&window=${window}`);

// ── Application management (v1.3): health, git-ref deploys, rollback ──
export type AppMetricQuery = "app_request_rate" | "app_latency" | "app_error_rate";
export type AccessTier = "private" | "workspace" | "authenticated" | "public";
export interface RuntimeHealth {
  health: string; ready: boolean; restart_count: number;
  crash_reason: string | null; exit_code: number | null;
  single_replica: boolean; pre_crash_logs: string | null;
}
export interface DeployRecord { sha: string; ref: string; at: string; note?: string; }
export const getRuntimeHealth = (id: string) => bff<RuntimeHealth>(`/runtimes/${id}/health`);
/** One deploy or rollback attempt. It runs in the background: poll it until `done`. */
export type DeployStep = "queued" | "fetch" | "install" | "checkout" | "restart" | "start" | "done";
export interface DeployAttempt {
  deploy_id: string; runtime_id: string; kind: "deploy" | "rollback"; ref: string;
  status: "queued" | "running" | "succeeded" | "failed"; step: DeployStep; done: boolean;
  commit_sha: string | null; previous_sha: string | null;
  reason: string | null; log_tail: string | null;
  created_at: string; updated_at: string; finished_at: string | null;
  requested_by_name?: string | null;
}
/** Where a deploy came from. `client`, `agent` and `conversation` are what the
 * caller said about itself; only `connection` is established by the platform. */
export interface DeployOrigin {
  client?: string | null; agent?: string | null; conversation?: string | null;
  /** session | api_key | app_key | mcp:<client id> */
  connection?: string | null;
}
export interface RuntimeDeploys {
  deploys: DeployRecord[]; latest?: DeployAttempt | null;
  attempts?: (DeployAttempt & DeployOrigin)[];
  created?: (DeployOrigin & { requested_by_name: string | null; created_at: string }) | null;
}
export const getRuntimeDeploys = (id: string) => bff<RuntimeDeploys>(`/runtimes/${id}/deploys`);
export const getRuntimeDeploy = (id: string, deployId: string) =>
  bff<DeployAttempt>(`/runtimes/${id}/deploys/${deployId}`);
/** Starts a deploy and returns at once; follow it with getRuntimeDeploy. */
export const deployRuntime = (id: string, ref: string) =>
  bff<DeployAttempt>(`/runtimes/${id}/deploy`, { method: "POST", body: JSON.stringify({ ref }) });
export const rollbackRuntime = (id: string, sha?: string) =>
  bff<DeployAttempt>(`/runtimes/${id}/rollback`, { method: "POST", body: JSON.stringify(sha ? { sha } : {}) });

export interface Snapshot { name: string; created?: string; size?: string; usercreated?: boolean; }
export const getSnapshots = (id: string) =>
  bff<{ volume: string | null; snapshots: Snapshot[] }>(`/runtimes/${id}/snapshots`);
export const createSnapshot = (id: string, name?: string) =>
  bff<{ snapshot: string; volume: string }>(
    `/runtimes/${id}/snapshot`, { method: "POST", body: JSON.stringify(name ? { name } : {}) });
export const upgradeRuntime = (id: string) =>
  bff<{ upgraded: boolean; version_number?: number; image: string }>(
    `/runtimes/${id}/upgrade`, { method: "POST", body: "{}" });

export const getWorkspaceRollup = (org: string) =>
  bff<WorkspaceRollup>(`/metrics/query?query=workspace_rollup&workspace=${encodeURIComponent(org)}`);

// ── Observability ──
export interface WorkloadMetrics { cpu_millicores: number; memory_mib: number; cpus?: number; memory_mb?: number; }
export const getWorkloadMetrics = (owner: string, repo: string, id: string) =>
  bff<WorkloadMetrics>(`${P(owner, repo)}/runtimes/${id}/metrics`);

// ── Cycle 1: delete/rename, logs, package mgmt ──
export const deleteProject = (owner: string, repo: string) =>
  bff<void>(P(owner, repo), { method: "DELETE" });
export const renameProject = (owner: string, repo: string, name: string) =>
  bff<{ name: string }>(P(owner, repo), { method: "PATCH", body: JSON.stringify({ name }) });
export const deleteWorkspace = (org: string, cascade = false) =>
  bff<void>(`/workspaces/${encodeURIComponent(org)}?cascade=${cascade}`, { method: "DELETE" });
export const getWorkloadLogs = (owner: string, repo: string, id: string, tail = 300) =>
  bff<{ logs: string }>(`${P(owner, repo)}/runtimes/${id}/logs?tail=${tail}`);
export interface PackageReq { name: string; version?: string; }
/** All installable releases of a PyPI project, newest first (BFF-cached). */
export interface PypiVersions { name: string; latest?: string | null; versions: string[]; }
export const getPypiVersions = (name: string) =>
  bff<PypiVersions>(`/pypi/${encodeURIComponent(name)}/versions`);
export const createPackage = (body: { name: string; description?: string; requirements: PackageReq[] }) =>
  bff<Package>("/packages", { method: "POST", body: JSON.stringify(body) });
export const updatePackage = (id: string, body: { name?: string; requirements?: PackageReq[] }) =>
  bff<Package>(`/packages/${id}`, { method: "PATCH", body: JSON.stringify(body) });
export const deletePackage = (id: string) =>
  bff<void>(`/packages/${id}`, { method: "DELETE" });

// ── Landing workspace cards ──
export const getAllWorkloads = () => bff<RuntimeDTO[]>("/runtimes");

// ── Cycle 2: global workload actions (by id, no project scope) ──
export const wlHibernate = (id: string) => bff<RuntimeDTO>(`/runtimes/${id}/hibernate`, { method: "POST" });
export const wlResume = (id: string) => bff<RuntimeDTO>(`/runtimes/${id}/resume`, { method: "POST" });
export const wlDelete = (id: string) => bff<void>(`/runtimes/${id}`, { method: "DELETE" });
export const wlConnect = (id: string) => bff<{ url: string }>(`/runtimes/${id}/connect`);
export const wlLogs = (id: string, tail = 300) => bff<{ logs: string }>(`/runtimes/${id}/logs?tail=${tail}`);
export const wlMetrics = (id: string) => bff<WorkloadMetrics>(`/runtimes/${id}/metrics`);

/**
 * Freeze / thaw a Development Workload (spec e9523fa8 D12, Phase 1c).
 *
 * `/resume` is already un-hibernate, so pause gets its own verb pair rather
 * than overloading it. Both are inert until `workloads.pause_enabled` is on.
 */
export const pauseWorkload = (id: string) =>
  bff<RuntimeDTO>(`/runtimes/${id}/pause`, { method: "POST", body: "{}" });
export const unpauseWorkload = (id: string) =>
  bff<RuntimeDTO>(`/runtimes/${id}/unpause`, { method: "POST", body: "{}" });

// ── Favorites: per-user stars on Projects and Workloads (spec e9523fa8 D15) ──
export type FavoriteEntity = "project" | "workload";

/** A starred Workload, hydrated enough to render and launch in place. */
export interface FavoriteWorkload extends RuntimeDTO {
  project_ref?: string | null;
  starred_at?: string | null;
}
export interface FavoriteProject {
  ref: string;
  workspace: string;
  project: string;
  workload_count: number;
  running_count: number;
  last_commit?: string | null;
  last_commit_at?: string | null;
  starred_at?: string | null;
}
export interface Favorites {
  workloads: FavoriteWorkload[];
  projects: FavoriteProject[];
}

export const getFavorites = () => bff<Favorites>("/favorites");
export const addFavorite = (type: FavoriteEntity, id: string) =>
  bff<void>(`/favorites/${type}/${id}`, { method: "PUT" });
export const removeFavorite = (type: FavoriteEntity, id: string) =>
  bff<void>(`/favorites/${type}/${id}`, { method: "DELETE" });

// ── Identity (nav user menu) ──
export interface Me {
  email: string;
  forgejo_username: string;
  display_name: string;
  role: string;
  is_admin: boolean;
}
export const getMe = () => bff<Me>("/me");

// ── Lake browsing (Lake access panel) ──
export interface LakeColumn { name: string; type: string; }
export const getLakeTables = () => bff<{ tables: string[] }>("/lake/tables");
export const getLakeSchema = (ns: string, table: string) =>
  bff<{ columns: LakeColumn[] }>(`/lake/schema?ns=${encodeURIComponent(ns)}&table=${encodeURIComponent(table)}`);

// ── Goal batch 2: packages/files/storage/admin ──
export interface TreeMetaEntry {
  path: string; type: string; size?: number | null;
  last_commit_message: string; last_commit_at?: string | null;
  last_commit_by?: string | null;
}
export const getTreeMeta = (owner: string, repo: string, ref = "main") =>
  bff<{ sha: string; tree: TreeMetaEntry[]; truncated: boolean }>(`${P(owner, repo)}/tree-meta?ref=${ref}`);

export const commitWorkload = (id: string, message: string) =>
  bff<{ committed: boolean; commit_sha?: string; detail?: string }>(
    `/runtimes/${id}/commit`, { method: "POST", body: JSON.stringify({ message }) });

export const deleteVolume = (namespace: string) =>
  bff<void>(`/volumes/${encodeURIComponent(namespace)}`, { method: "DELETE" });

export interface VolumeSummary {
  volume_count: number; total_storage_gb: number;
  orphaned_count: number; orphaned_storage_gb: number;
  by_status: Record<string, { count: number; storage_gb: number }>;
  by_owner: Record<string, { count: number; storage_gb: number }>;
}
export const getVolumesSummary = () => bff<VolumeSummary>("/volumes/summary");
export const purgeOrphanedVolumes = () =>
  bff<{ purged: number; skipped_locked: number }>("/volumes/purge-orphaned", { method: "POST" });
export const pinVolume = (namespace: string, locked: boolean) =>
  bff<{ locked: boolean }>(`/volumes/${encodeURIComponent(namespace)}/pin`,
    { method: "POST", body: JSON.stringify({ locked }) });

// ── Volume Inspector: ephemeral container + terminal on a retained volume ──
export interface InspectState { namespace: string; slug?: string; phase: string | null; ready?: boolean; }
export const startInspect = (namespace: string) =>
  bff<InspectState>(`/volumes/${encodeURIComponent(namespace)}/inspect`, { method: "POST" });
export const inspectStatus = (namespace: string) =>
  bff<InspectState>(`/volumes/${encodeURIComponent(namespace)}/inspect`);
export const stopInspect = (namespace: string) =>
  bff<void>(`/volumes/${encodeURIComponent(namespace)}/inspect`, { method: "DELETE" });

export interface LonghornMetrics {
  available: boolean; capacity_gib?: number; available_gib?: number; used_gib?: number;
  scheduled_gib?: number; volume_count?: number; degraded_count?: number; node_count?: number;
}
export const getLonghorn = () => bff<LonghornMetrics>("/volumes/longhorn");

export interface ReaperConfig {
  hibernate_enabled: boolean; idle_hibernate_hours: number;
  delete_enabled: boolean; delete_after_hibernated_days: number;
}
export interface ReaperPreview {
  rules: ReaperConfig;
  would_hibernate: Array<{ id: string; name: string; owner?: string | null }>;
  would_delete: Array<{ id: string; name: string; owner?: string | null }>;
}
export const getReaper = () => bff<ReaperConfig>("/admin/reaper");
export const putReaper = (cfg: ReaperConfig) =>
  bff<ReaperConfig>("/admin/reaper", { method: "PUT", body: JSON.stringify(cfg) });
export const getReaperPreview = () => bff<ReaperPreview>("/admin/reaper/preview");

// ── Wrapper page: embedded instance + git bar ──
export interface GitFile { status: string; path: string; }
export interface GitStatus {
  branch: string; dirty: number; ahead: number;
  last_sha: string; last_message: string; last_when: string; repo: string;
  files?: GitFile[];
}
export const wlGit = (id: string, files = false) =>
  bff<GitStatus>(`/runtimes/${id}/git${files ? "?files=true" : ""}`);

// ── Models: gateway catalog (adapter via BFF, WS 9ef270c6) ──
export interface ModelAlias {
  alias: string;
  tier: string;
  description: string;
  backing_model: string | null;
  available: boolean;
}
export interface ModelsCatalog {
  aliases: ModelAlias[];
  passthrough: boolean;
  gateway: { healthy: boolean; url: string };
}
export const getModelsCatalog = () => bff<ModelsCatalog>("/models");

// ── Env vars & secrets (hierarchical: platform/workspace/project, WS 2e20b90c) ──
export type EnvScopeLevel = "platform" | "workspace" | "project";
export type EnvVarType = "plain" | "secret";
export interface EnvVar {
  id: string;
  scope_level: EnvScopeLevel;
  scope_ref: string | null;
  key: string;
  type: EnvVarType;
  value: string | null; // plain value; ALWAYS null for secrets (write-only)
  is_set: boolean;
  enabled: boolean;
  description: string | null;
  created_by: string | null;
  updated_by: string | null;
  created_at: string;
  updated_at: string;
}
export interface EnvSource {
  level: "platform" | "workspace" | "project" | "system";
  scope_ref: string | null;
}
export interface EffectiveEnvVar {
  key: string;
  type: "plain" | "secret" | "system-managed";
  value: string | null; // masked "••••••" for secrets; null for system-managed
  source: EnvSource;
  shadows: EnvSource[];
  system_managed: boolean;
}
export interface EffectiveEnvSet {
  project: string;
  entries: EffectiveEnvVar[];
}

export const getEnvVars = (scopeLevel: EnvScopeLevel, scopeRef?: string) =>
  bff<EnvVar[]>(
    `/env?scope_level=${scopeLevel}${scopeRef ? `&scope_ref=${encodeURIComponent(scopeRef)}` : ""}`
  );
export const createEnvVar = (body: {
  scope_level: EnvScopeLevel; scope_ref?: string; key: string; type: EnvVarType;
  value: string; description?: string;
}) => bff<EnvVar>("/env", { method: "POST", body: JSON.stringify(body) });
export const updateEnvVar = (
  id: string, body: { value?: string; enabled?: boolean; description?: string },
) => bff<EnvVar>(`/env/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify(body) });
export const deleteEnvVar = (id: string) =>
  bff<void>(`/env/${encodeURIComponent(id)}`, { method: "DELETE" });
export const getEffectiveEnv = (project: string) =>
  bff<EffectiveEnvSet>(`/env/effective?project=${encodeURIComponent(project)}`);

// What a specific running instance actually received at spin-up.
export interface InjectedEnvEntry {
  key: string;
  type: "plain" | "secret" | "system";
  value: string | null; // present for plain only; null (masked) for secret/system
}
export interface InjectedEnvView {
  instance_id: string;
  injected: boolean;
  entries: InjectedEnvEntry[];
}
export const getInjectedEnv = (owner: string, repo: string, id: string) =>
  bff<InjectedEnvView>(`${P(owner, repo)}/runtimes/${id}/injected-env`);

// ── Models usage rollups (events:models via adapter, WS 622b1ff5) ──
export interface UsageRow {
  requests: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  workspace?: string;
  alias?: string;
  owner_id?: string;
  owner_name?: string;
}
export interface ModelsUsage {
  available: boolean;
  detail?: string;
  by_workspace: UsageRow[];
  by_alias: UsageRow[];
  by_owner: UsageRow[];
  total_tokens: number;
  total_requests: number;
  event_count: number;
}
export const getModelsUsage = () => bff<ModelsUsage>("/models/usage");

// ── Model Hub observability: live traffic + session logs (admin, WS c3839763) ──
export interface ModelsObserveSummary {
  available: boolean;
  detail?: string;
  as_of_ms: number;
  window_minutes: number;
  gateway: { healthy: boolean; url: string };
  requests: number;
  completed: number;
  failed: number;
  error_rate: number;
  requests_per_min: number;
  total_tokens: number;
  rate_limited: number;
  quota_warnings: number;
  cache_hits: number;
  empty_completions: number;
  latency_ms: { p50: number | null; p95: number | null; max: number | null; samples: number };
  top_errors: Array<{
    error_class: string; alias: string; status_code: number | null;
    resolved_model: string; detail: string; count: number;
  }>;
  by_alias: Array<{ alias: string; requests: number }>;
  by_workspace: Array<{ workspace: string; requests: number }>;
  by_owner: Array<{ owner_id: string; requests: number; owner_name: string }>;
  bodies_captured: boolean;
}
export interface ModelsLogEntry {
  id: string;
  ts_ms: number;
  event_type: string;
  kind: "ok" | "error" | "rate_limited" | "quota" | "info";
  alias: string;
  resolved_model: string;
  status_code: number | null;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  latency_ms: number | null;
  cache_hit: boolean | null;
  retry_after: number | null;
  empty_completion: boolean | null;
  error_class: string;
  error_detail: string;
  workspace: string;
  instance_id: string;
  owner_id: string;
  owner_name: string;
  key_type: string;
  count: number | null;
  minute: number | null;
  body_preview?: { prompt: string; completion: string };
}
export interface ModelsLogs {
  available: boolean;
  detail?: string;
  entries: ModelsLogEntry[];
  count: number;
  bodies_captured: boolean;
}
export const getModelsObserveSummary = (windowMinutes = 15) =>
  bff<ModelsObserveSummary>(`/models/observe/summary?window=${windowMinutes}`);
export const getModelsObserveLogs = (filters: {
  instance_id?: string; workspace?: string; alias?: string; kind?: string; limit?: number;
} = {}) => {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(filters)) if (v) qs.set(k, String(v));
  return bff<ModelsLogs>(`/models/observe/logs${qs.toString() ? `?${qs}` : ""}`);
};

// ── Model Serving: Deployed Models registry + deployment + keys ─────────────
// (distinct product from the Model Gateway above — "Models" in the top nav is
// the LLM catalog; this section is trained-model REST endpoints.)

/**
 * Multipart upload through the BFF. `bff()` forces a JSON Content-Type, which
 * breaks FormData (the browser must set the multipart boundary itself), so
 * artifact uploads go through this sibling instead. Same auth, same error
 * envelope: 400 detail is a human-readable validation rejection (can be
 * multi-line), 502 means the validation sandbox itself failed (retryable).
 */
export async function bffUpload<T>(path: string, form: FormData): Promise<T> {
  const resp = await authedBffFetch(path, { method: "POST", body: form });
  if (!resp.ok) {
    let detail = `upload failed (${resp.status})`;
    try {
      detail = (await resp.json()).detail || detail;
    } catch {
      /* keep default */
    }
    throw new ApiError(detail, resp.status);
  }
  return resp.json();
}

export type ServingFlavor = "xgboost" | "sklearn" | "lightgbm" | "pyfunc";
export type ServingValidationStatus = "pending" | "validating" | "valid" | "rejected";
export type DeploymentStatus =
  | "deploying" | "healthy" | "failed" | "promoting" | "idle" | "stopped";
export type ServingAuthMode = "api_key" | "public";
export type ResourceProfile = "small" | "medium" | "large";

export interface SignatureField { name?: string; type: string; }
export interface ModelSignature { inputs: SignatureField[]; outputs: SignatureField[]; }

export interface ServingVersion {
  id: string;
  version: number;
  flavor: ServingFlavor;
  artifact_size: number;
  signature: ModelSignature;
  source: string;
  validation_status: ServingValidationStatus;
  validation_message?: string | null;
  created_at: string;
}

export interface Deployment {
  id: string;
  model_id: string;
  active_version_id: string | null;
  runtime_id: string | null;
  runtime_url: string | null;
  status: DeploymentStatus;
  status_message?: string | null;
  auth_mode: ServingAuthMode;
  public_confirmed_by?: string | null;
  public_confirmed_at?: string | null;
  resource_profile: ResourceProfile;
  logging_enabled: boolean;
  sampling_pct: number;
  created_at: string;
  updated_at: string;
  /** Version NUMBER of the active version (not its id). */
  active_version?: number;
}

export interface ServedModel {
  id: string;
  name: string;
  slug: string;
  description?: string | null;
  created_at: string;
  deployment?: Deployment | null;
}
export interface ServedModelDetail extends ServedModel {
  deployment: Deployment | null;
  versions: ServingVersion[];
}

export interface ServingKey {
  id: string;
  name: string;
  prefix: string;
  rps_limit?: number | null;
  created_at: string;
  last_used_at?: string | null;
  revoked_at?: string | null;
}
/** POST /keys and /rotate return the raw key EXACTLY once — never again. */
export interface MintedServingKey extends ServingKey {
  key: string;
  rotated_from?: string;
}

export interface DeployHistoryEntry extends DeployOrigin {
  action: string;
  version?: number | null;
  status: "started" | "succeeded" | "failed" | "aborted";
  message?: string | null;
  started_at: string;
  finished_at?: string | null;
  actor?: string | null;
  actor_name?: string | null;
  commit?: string | null;
}

const SV = (ws: string, proj: string) =>
  `/serving/workspaces/${encodeURIComponent(ws)}/projects/${encodeURIComponent(proj)}`;
const SVM = (ws: string, proj: string, slug: string) =>
  `${SV(ws, proj)}/models/${encodeURIComponent(slug)}`;

export const getServedModels = (ws: string, proj: string) =>
  bff<{ models: ServedModel[] }>(`${SV(ws, proj)}/models`);
export const createServedModel = (
  ws: string, proj: string,
  body: { name: string; slug: string; description?: string },
) => bff<ServedModel>(`${SV(ws, proj)}/models`, { method: "POST", body: JSON.stringify(body) });
export const getServedModel = (ws: string, proj: string, slug: string) =>
  bff<ServedModelDetail>(SVM(ws, proj, slug));
export const deleteServedModel = (ws: string, proj: string, slug: string) =>
  bff<void>(SVM(ws, proj, slug), { method: "DELETE" });

/** Multipart artifact upload; success can take 10-40s (sandbox load-check). */
export const uploadServingVersion = (
  ws: string, proj: string, slug: string,
  args: { file: File; signature?: string; source?: string; sourceDetail?: string },
) => {
  const form = new FormData();
  form.append("file", args.file);
  if (args.signature) form.append("signature", args.signature);
  if (args.source) form.append("source", args.source);
  if (args.sourceDetail) form.append("source_detail", args.sourceDetail);
  return bffUpload<ServingVersion>(`${SVM(ws, proj, slug)}/versions`, form);
};
export const createVersionFromRuntime = (
  ws: string, proj: string, slug: string,
  body: { runtime_id: string; path: string; signature?: string },
) => bff<ServingVersion>(`${SVM(ws, proj, slug)}/versions/from-runtime`,
  { method: "POST", body: JSON.stringify(body) });
export const createVersionFromForge = (
  ws: string, proj: string, slug: string,
  body: {
    kind: "repo" | "package"; path?: string; ref?: string;
    package?: string; package_version?: string; package_file?: string; signature?: string;
  },
) => bff<ServingVersion>(`${SVM(ws, proj, slug)}/versions/from-forge`,
  { method: "POST", body: JSON.stringify(body) });

export const createDeployment = (
  ws: string, proj: string, slug: string,
  body: { version?: number; auth_mode: ServingAuthMode; resource_profile: ResourceProfile },
) => bff<Deployment>(`${SVM(ws, proj, slug)}/deployment`,
  { method: "POST", body: JSON.stringify(body) });
export const getDeployment = (ws: string, proj: string, slug: string) =>
  bff<Deployment>(`${SVM(ws, proj, slug)}/deployment`);
export const promoteDeployment = (ws: string, proj: string, slug: string, version: number) =>
  bff<Deployment>(`${SVM(ws, proj, slug)}/deployment/promote`,
    { method: "POST", body: JSON.stringify({ version }) });
/** Omit `version` to roll back to the previous one. */
export const rollbackDeployment = (ws: string, proj: string, slug: string, version?: number) =>
  bff<Deployment>(`${SVM(ws, proj, slug)}/deployment/rollback`,
    { method: "POST", body: JSON.stringify(version != null ? { version } : {}) });
export const deleteDeployment = (ws: string, proj: string, slug: string) =>
  bff<void>(`${SVM(ws, proj, slug)}/deployment`, { method: "DELETE" });
export const getDeploymentHistory = (ws: string, proj: string, slug: string) =>
  bff<{ history: DeployHistoryEntry[] }>(`${SVM(ws, proj, slug)}/deployment/history`);

export const getServingKeys = (ws: string, proj: string, slug: string) =>
  bff<{ keys: ServingKey[] }>(`${SVM(ws, proj, slug)}/deployment/keys`);
export const createServingKey = (
  ws: string, proj: string, slug: string, body: { name: string; rps_limit?: number },
) => bff<MintedServingKey>(`${SVM(ws, proj, slug)}/deployment/keys`,
  { method: "POST", body: JSON.stringify(body) });
export const rotateServingKey = (ws: string, proj: string, slug: string, keyId: string) =>
  bff<MintedServingKey>(`${SVM(ws, proj, slug)}/deployment/keys/${encodeURIComponent(keyId)}/rotate`,
    { method: "POST", body: "{}" });
export const revokeServingKey = (ws: string, proj: string, slug: string, keyId: string) =>
  bff<void>(`${SVM(ws, proj, slug)}/deployment/keys/${encodeURIComponent(keyId)}`,
    { method: "DELETE" });
/** 403 = platform gate off; 400 = needs confirm_public. Workspace-admin only. */
export const setServingAuthMode = (
  ws: string, proj: string, slug: string,
  body: { auth_mode: ServingAuthMode; confirm_public?: boolean },
) => bff<Deployment>(`${SVM(ws, proj, slug)}/deployment/auth-mode`,
  { method: "POST", body: JSON.stringify(body) });

/** Keyless test console — works in both auth modes. Body is a raw JSON array. */
export interface ServingInferResult {
  predictions: unknown[];
  model_version: number;
  request_id: string;
}
export const servingTestInfer = (
  ws: string, proj: string, model: string, records: unknown[], proba: boolean,
) => bff<ServingInferResult>(
  `/serving-test/${encodeURIComponent(ws)}/${encodeURIComponent(proj)}/${encodeURIComponent(model)}/infer?proba=${proba}`,
  { method: "POST", body: JSON.stringify(records) });

/** Browse a running dev Runtime's PV (403 = not yours, 409 = not running). */
export interface PvEntry { name: string; type: "dir" | "file"; size?: number | null; }
export const getPvFiles = (runtimeId: string, path = "") =>
  bff<{ path: string; entries: PvEntry[] }>(
    `/runtimes/${encodeURIComponent(runtimeId)}/pv-files${path ? `?path=${encodeURIComponent(path)}` : ""}`);

// ── App launcher (apps.foundry.<domain>) ────────────────────────────────────

export interface LauncherApp {
  id: string;
  name: string;
  project: string;
  subdomain: string;
  url: string | null;
  status: string | null;
  status_message: string;
  access_tier: string | null;
  owner: string;
  mine: boolean;
  /** Favicon inlined by the BFF as a data URI, or null for a monogram tile. */
  icon: string | null;
}

export const listApps = () =>
  bff<{ apps: LauncherApp[]; base_domain: string }>("/apps");

// ── Deployments page: applications and models in one list (CAT-400) ─────────

export interface ModelCall {
  deployment_id: string; workspace: string; project: string; slug: string; name: string;
  last_called_at: string;
}
export interface DeploymentRow {
  kind: "application" | "model";
  id: string;
  runtime_id: string | null;
  name: string;
  slug?: string;                 // models
  workspace: string | null;
  project: string | null;
  status: string;
  status_message: string;
  url?: string | null;           // applications; a model's address is built here
  access: AccessTier;
  owner_id: string; owner_name: string | null; mine: boolean; locked: boolean;
  cpus: number | null; memory_mb: number | null; storage_gb: number | null;
  commit: string | null; version: number | null;
  created_at: string;
  last_deploy: (DeployOrigin & {
    kind: string; status: string; at: string; by: string | null;
  }) | null;
  use: {
    state: "active" | "unused" | "unknown"; days: number;
    last_used_at: string | null; known_since: string | null;
  };
  role: string;
  /** What the server would let this person do; offer nothing else. */
  actions: string[];
  calls?: ModelCall[];           // applications
}
export interface DeploymentsList {
  deployments: DeploymentRow[];
  /** From when on calls to models are recorded; null when they are not. */
  calls_known_since: string | null;
  unavailable: ("applications" | "models")[];
}
export const listDeployments = () => bff<DeploymentsList>("/deployments");

export const stopRuntime = (id: string) =>
  bff<unknown>(`/runtimes/${id}/stop`, { method: "POST" });
export const setRuntimeAccess = (id: string, access_tier: AccessTier) =>
  bff<unknown>(`/runtimes/${id}/access`, { method: "PATCH", body: JSON.stringify({ access_tier }) });
/** A transfer of an application. It runs in the background: poll it until `done`. */
export interface RuntimeTransfer {
  transfer_id: string; status: "running" | "succeeded" | "failed"; done: boolean;
  owner_name: string; reason: string | null; next: string | null;
}
export const transferRuntime = (id: string, new_owner_email: string) =>
  bff<RuntimeTransfer>(`/runtimes/${id}/transfer`,
    { method: "POST", body: JSON.stringify({ new_owner_email }) });
export const getRuntimeTransfer = (id: string, transferId: string) =>
  bff<RuntimeTransfer>(`/runtimes/${id}/transfers/${transferId}`);
export const setDeploymentAccess = (ws: string, proj: string, slug: string, access: AccessTier) =>
  bff<unknown>(`${SVM(ws, proj, slug)}/deployment/access`,
    { method: "PUT", body: JSON.stringify({ access }) });
export const transferDeployment = (ws: string, proj: string, slug: string, new_owner_email: string) =>
  bff<unknown>(`${SVM(ws, proj, slug)}/deployment/transfer`,
    { method: "POST", body: JSON.stringify({ new_owner_email }) });
