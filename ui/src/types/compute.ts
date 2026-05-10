/**
 * Types for the Compute (Workspaces) module.
 *
 * Mirrors backend models in `models/compute.py`. Field names intentionally
 * match the backend's snake_case so we can pass responses through without
 * remapping.
 */

export type WorkspaceStatus =
  | "pending"
  | "provisioning"
  | "ready"
  | "stopped"
  | "starting"
  | "stopping"
  | "terminating"
  | "terminated"
  | "error";

export type WorkspaceAccessLevel = "reader" | "editor" | "admin";

export type ComputeRuntimeSourceType = "builtin" | "imported" | "dockerfile";
export type ComputeRuntimeStatus = "ready" | "building" | "failed" | "disabled";
export type ComputeBuildStatus = "pending" | "building" | "complete" | "failed";

// ---------------------------------------------------------------------------
// Package bundles
// ---------------------------------------------------------------------------

export interface PackageRequirement {
  name: string;
  version?: string | null;
  extras?: string[] | null;
}

export interface PackageBundle {
  id: string;
  name: string;
  description?: string | null;
  requirements: PackageRequirement[];
  owner_id?: string | null;
  owner_name?: string | null;
  created_at: string;
  updated_at: string;
}

export interface PackageBundleCreate {
  name: string;
  description?: string | null;
  requirements: PackageRequirement[];
}

export type PackageBundleUpdate = Partial<PackageBundleCreate>;

// ---------------------------------------------------------------------------
// Git repos
// ---------------------------------------------------------------------------

export interface GitRepo {
  id: string;
  name: string;
  url: string;
  branch: string;
  credentials_secret_ref?: string | null;
  owner_id?: string | null;
  owner_name?: string | null;
  created_at: string;
  updated_at: string;
}

export interface GitRepoCreate {
  name: string;
  url: string;
  branch?: string;
  credentials_secret_ref?: string | null;
}

export type GitRepoUpdate = Partial<GitRepoCreate>;

// ---------------------------------------------------------------------------
// Runtimes / builds
// ---------------------------------------------------------------------------

export interface Runtime {
  id: string;
  slug: string;
  name: string;
  description?: string | null;
  image: string;
  app_port: number;
  source_type: ComputeRuntimeSourceType;
  source_image?: string | null;
  has_dockerfile: boolean;
  status: ComputeRuntimeStatus;
  owner_id?: string | null;
  owner_name?: string | null;
  active_version_id?: string | null;
  active_version_number?: number | null;
  active_image_tag?: string | null;
  version_count?: number;
  created_at: string;
  updated_at: string;
}

export interface RuntimeImportRequest {
  name: string;
  description?: string | null;
  source_image: string;
  app_port?: number;
  slug?: string | null;
}

export interface RuntimeBuildRequest {
  name: string;
  description?: string | null;
  dockerfile: string;
  app_port?: number;
  slug?: string | null;
}

export interface ComputeBuild {
  id: string;
  runtime_id: string;
  kaniko_job_name: string;
  status: ComputeBuildStatus;
  logs?: string | null;
  started_by?: string | null;
  started_at: string;
  finished_at?: string | null;
  version_number?: number | null;
  image_tag?: string | null;
  dockerfile?: string | null;
  note?: string | null;
  is_active?: boolean;
}

// ---------------------------------------------------------------------------
// Templates
// ---------------------------------------------------------------------------

export interface Template {
  id: string;
  name: string;
  description?: string | null;
  runtime_id: string;
  runtime_name?: string | null;
  package_id?: string | null;
  package_name?: string | null;
  git_repo_id?: string | null;
  git_repo_name?: string | null;
  cpus: number;
  memory_mb: number;
  storage_gb: number;
  owner_id?: string | null;
  owner_name?: string | null;
  created_at: string;
  updated_at: string;
}

export interface TemplateCreate {
  name: string;
  description?: string | null;
  runtime_id: string;
  package_id?: string | null;
  git_repo_id?: string | null;
  cpus?: number;
  memory_mb?: number;
  storage_gb?: number;
}

export type TemplateUpdate = Partial<TemplateCreate>;

// ---------------------------------------------------------------------------
// Workspaces
// ---------------------------------------------------------------------------

export interface InitProgress {
  total: number;
  completed: number;
  current?: string | null;
}

export interface WorkspaceMetrics {
  cpu_millicores?: number | null;
  cpu_cores?: number | null;
  memory_mib?: number | null;
  disk_used_mib?: number | null;
  disk_total_mib?: number | null;
}

export interface Workspace {
  id: string;
  slug: string;
  name: string;
  description?: string | null;
  status: WorkspaceStatus;
  status_message?: string | null;
  provision_phase?: string | null;
  runtime_id: string;
  runtime_name?: string | null;
  runtime_slug?: string | null;
  runtime_app_port?: number | null;
  package_id?: string | null;
  package_name?: string | null;
  git_repo_id?: string | null;
  git_repo_name?: string | null;
  template_id?: string | null;
  cpus: number;
  memory_mb: number;
  storage_gb: number;
  namespace: string;
  ingress_host?: string | null;
  workspace_url?: string | null;
  ssh_nodeport?: number | null;
  locked: boolean;
  owner_id: string;
  owner_name?: string | null;
  effective_access?: WorkspaceAccessLevel | null;
  init_progress?: InitProgress | null;
  metrics?: WorkspaceMetrics | null;
  created_at: string;
  updated_at: string;
  ready_at?: string | null;
  last_started_at?: string | null;
  last_stopped_at?: string | null;
  terminated_at?: string | null;
}

export interface WorkspaceListResponse {
  workspaces: Workspace[];
  total: number;
}

export interface WorkspaceCreate {
  name: string;
  description?: string | null;
  template_id?: string | null;
  runtime_id?: string | null;
  runtime_version_id?: string | null;
  package_id?: string | null;
  git_repo_id?: string | null;
  cpus?: number | null;
  memory_mb?: number | null;
  storage_gb?: number | null;
  slug?: string | null;
}

export interface WorkspaceUpdate {
  name?: string | null;
  description?: string | null;
  locked?: boolean | null;
}

export interface WorkspaceGroupAccess {
  group_id: string;
  group_name?: string | null;
  access_level: WorkspaceAccessLevel;
  granted_at: string;
  granted_by?: string | null;
}

export interface WorkspaceAccessUpdate {
  grants: WorkspaceGroupAccess[];
}

// ---------------------------------------------------------------------------
// Cluster metrics (admin UI)
// ---------------------------------------------------------------------------

export interface NodeInfo {
  name: string;
  ready: boolean;
  cpu_cores: number;
  memory_gib: number;
  used_cpu_cores?: number | null;
  used_memory_gib?: number | null;
}

export interface StorageContainer {
  pvc_name: string;
  namespace: string;
  storage_class?: string | null;
  workspace_id?: string | null;
  workspace_slug?: string | null;
  workspace_name?: string | null;
  workspace_status?: string | null;
  runtime_slug?: string | null;
  pvc_phase: string;
  pv_name?: string | null;
  pv_capacity_bytes?: number | null;
  pv_phase?: string | null;
  requested_bytes: number;
  used_bytes?: number | null;
  available_bytes?: number | null;
  utilization_percent?: number | null;
  usage_source?: string | null;
  orphan: boolean;
  created_at?: string | null;
}

export interface StorageContainerSummary {
  total_pvs: number;
  total_requested_bytes: number;
  total_used_bytes: number;
  measured_usage_containers: number;
  running_count: number;
  running_requested_bytes: number;
  stopped_count: number;
  stopped_requested_bytes: number;
  errored_count: number;
  errored_requested_bytes: number;
  orphan_count: number;
  orphan_requested_bytes: number;
}

export interface StorageContainersResponse {
  summary: StorageContainerSummary;
  containers: StorageContainer[];
}

// ---------------------------------------------------------------------------
// Cluster dashboard for the user-facing Workspaces tab
// ---------------------------------------------------------------------------

export interface DashboardPoint {
  t: number;
  v: number;
}

export interface ClusterDashboard {
  nodes: { ready: number; total: number };
  cpu: {
    used: number;
    total: number;
    percent: number;
    unit: string;
    history: DashboardPoint[];
  };
  memory: {
    used: number;
    total: number;
    percent: number;
    unit: string;
    history: DashboardPoint[];
  };
  workspaces: {
    active: number;
    ready: number;
    stopped: number;
    errored: number;
    pv_count: number;
    pv_provisioned_gib: number;
  };
}

export interface ClusterMetrics {
  nodes: NodeInfo[];
  nodes_ready: number;
  nodes_total: number;
  total_cpu_cores: number;
  used_cpu_cores: number;
  total_memory_gib: number;
  used_memory_gib: number;
  total_pods: number;
  workspace_pods: number;
}
