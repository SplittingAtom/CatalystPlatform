/**
 * API client for the Compute (Workspaces) module.
 */

import { getAuthToken } from "./client";
import type { ApiResponse } from "./client";
import type {
  ClusterDashboard,
  ClusterMetrics,
  ComputeBuild,
  GitRepo,
  GitRepoCreate,
  GitRepoUpdate,
  PackageBundle,
  PackageBundleCreate,
  PackageBundleUpdate,
  Runtime,
  RuntimeBuildRequest,
  RuntimeImportRequest,
  StorageContainersResponse,
  Template,
  TemplateCreate,
  TemplateUpdate,
  Workspace,
  WorkspaceCreate,
  WorkspaceUpdate,
  WorkspaceListResponse,
  WorkspaceGroupAccess,
  WorkspaceAccessUpdate,
} from "@/types/compute";

export interface PyPiLookupResponse {
  name: string;
  latest: string;
  versions: string[];
}

export interface BuildLogsResponse {
  status: string;
  logs: string;
}

export interface WorkspaceFileEntry {
  name: string;
  type: "dir" | "file";
  size: number;
  mtime: number;
  perms: string;
}

export interface WorkspaceFileListResponse {
  path: string;
  entries: WorkspaceFileEntry[];
}

export interface WorkspaceFileReadResponse {
  path: string;
  size: number;
  content: string;
}

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

function getHeaders(): HeadersInit {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };
  const authToken = getAuthToken();
  if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
  return headers;
}

async function fetchComputeApi<T>(
  endpoint: string,
  options?: RequestInit
): Promise<ApiResponse<T>> {
  try {
    const response = await fetch(`${API_BASE}${endpoint}`, {
      ...options,
      headers: {
        ...getHeaders(),
        ...options?.headers,
      },
    });
    if (!response.ok) {
      const bodyText = await response.text();
      try {
        const parsed = JSON.parse(bodyText);
        return { error: parsed.detail || `HTTP ${response.status}` };
      } catch {
        return { error: bodyText || `HTTP ${response.status}` };
      }
    }
    if (response.status === 204) {
      return { data: undefined as unknown as T };
    }
    const data = await response.json();
    return { data };
  } catch (error) {
    return { error: String(error) };
  }
}

// ---------------------------------------------------------------------------
// Runtime catalog (read-only)
// ---------------------------------------------------------------------------

export function listAvailableRuntimes(): Promise<ApiResponse<Runtime[]>> {
  return fetchComputeApi<Runtime[]>("/workspaces/runtimes");
}

export function getWorkspacesDashboard(): Promise<
  ApiResponse<ClusterDashboard>
> {
  return fetchComputeApi<ClusterDashboard>("/workspaces/dashboard");
}

export function listAvailablePackages(): Promise<ApiResponse<PackageBundle[]>> {
  return fetchComputeApi<PackageBundle[]>("/workspaces/packages");
}

export function listAvailableGitRepos(): Promise<ApiResponse<GitRepo[]>> {
  return fetchComputeApi<GitRepo[]>("/workspaces/git-repos");
}

// ---------------------------------------------------------------------------
// Workspaces
// ---------------------------------------------------------------------------

export function listWorkspaces(
  includeTerminated = false,
): Promise<ApiResponse<WorkspaceListResponse>> {
  const qs = includeTerminated ? "?include_terminated=true" : "";
  return fetchComputeApi<WorkspaceListResponse>(`/workspaces${qs}`);
}

export function getWorkspace(
  workspaceId: string,
): Promise<ApiResponse<Workspace>> {
  return fetchComputeApi<Workspace>(`/workspaces/${workspaceId}`);
}

export function getWorkspaceOpenUrl(
  workspaceId: string,
): Promise<ApiResponse<{ url: string }>> {
  return fetchComputeApi<{ url: string }>(
    `/workspaces/${workspaceId}/open-url`,
  );
}

export function createWorkspace(
  payload: WorkspaceCreate,
): Promise<ApiResponse<Workspace>> {
  return fetchComputeApi<Workspace>("/workspaces", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updateWorkspace(
  workspaceId: string,
  payload: WorkspaceUpdate,
): Promise<ApiResponse<Workspace>> {
  return fetchComputeApi<Workspace>(`/workspaces/${workspaceId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function startWorkspace(
  workspaceId: string,
): Promise<ApiResponse<Workspace>> {
  return fetchComputeApi<Workspace>(`/workspaces/${workspaceId}/start`, {
    method: "POST",
  });
}

export function stopWorkspace(
  workspaceId: string,
): Promise<ApiResponse<Workspace>> {
  return fetchComputeApi<Workspace>(`/workspaces/${workspaceId}/stop`, {
    method: "POST",
  });
}

export function deleteWorkspace(
  workspaceId: string,
): Promise<ApiResponse<void>> {
  return fetchComputeApi<void>(`/workspaces/${workspaceId}`, {
    method: "DELETE",
  });
}

export function getWorkspaceLogs(
  workspaceId: string,
  tail = 500,
): Promise<ApiResponse<{ logs: string }>> {
  return fetchComputeApi<{ logs: string }>(
    `/workspaces/${workspaceId}/logs?tail=${tail}`,
  );
}

export interface WorkspaceRuntimeMetric {
  workspace_id: string;
  slug: string;
  cpu_millicores: number | null;
  cpu_cores: number | null;
  memory_mib: number | null;
  disk_used_mib: number | null;
  disk_total_mib: number | null;
}

export function getWorkspaceRuntimeMetrics(
  includeDisk = false,
): Promise<ApiResponse<{ workspaces: WorkspaceRuntimeMetric[] }>> {
  const qs = includeDisk ? "?include_disk=true" : "";
  return fetchComputeApi<{ workspaces: WorkspaceRuntimeMetric[] }>(
    `/workspaces/runtime-metrics${qs}`,
  );
}

export function listWorkspaceFiles(
  workspaceId: string,
  path: string,
): Promise<ApiResponse<WorkspaceFileListResponse>> {
  const qs = `?path=${encodeURIComponent(path)}`;
  return fetchComputeApi<WorkspaceFileListResponse>(
    `/workspaces/${workspaceId}/files${qs}`,
  );
}

export function readWorkspaceFile(
  workspaceId: string,
  path: string,
): Promise<ApiResponse<WorkspaceFileReadResponse>> {
  const qs = `?path=${encodeURIComponent(path)}`;
  return fetchComputeApi<WorkspaceFileReadResponse>(
    `/workspaces/${workspaceId}/files/read${qs}`,
  );
}

export function listWorkspaceAccess(
  workspaceId: string,
): Promise<ApiResponse<WorkspaceGroupAccess[]>> {
  return fetchComputeApi<WorkspaceGroupAccess[]>(
    `/workspaces/${workspaceId}/access`,
  );
}

export function replaceWorkspaceAccess(
  workspaceId: string,
  payload: WorkspaceAccessUpdate,
): Promise<ApiResponse<WorkspaceGroupAccess[]>> {
  return fetchComputeApi<WorkspaceGroupAccess[]>(
    `/workspaces/${workspaceId}/access`,
    { method: "PUT", body: JSON.stringify(payload) },
  );
}

// =========================================================================
// Admin endpoints (module: compute)
// =========================================================================

// Runtimes -----------------------------------------------------------------

export function adminListRuntimes(): Promise<ApiResponse<Runtime[]>> {
  return fetchComputeApi<Runtime[]>("/compute/runtimes");
}

export function adminImportRuntime(
  payload: RuntimeImportRequest,
): Promise<ApiResponse<Runtime>> {
  return fetchComputeApi<Runtime>("/compute/runtimes/import", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function adminBuildRuntime(
  payload: RuntimeBuildRequest,
): Promise<ApiResponse<Runtime>> {
  return fetchComputeApi<Runtime>("/compute/runtimes/build", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function adminUpdateRuntime(
  runtimeId: string,
  payload: Partial<{
    name: string;
    description: string | null;
    app_port: number;
    status: Runtime["status"];
  }>,
): Promise<ApiResponse<Runtime>> {
  return fetchComputeApi<Runtime>(`/compute/runtimes/${runtimeId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function adminDeleteRuntime(
  runtimeId: string,
): Promise<ApiResponse<void>> {
  return fetchComputeApi<void>(`/compute/runtimes/${runtimeId}`, {
    method: "DELETE",
  });
}

export function adminListBuilds(
  runtimeId: string,
  limit = 20,
): Promise<ApiResponse<ComputeBuild[]>> {
  return fetchComputeApi<ComputeBuild[]>(
    `/compute/runtimes/${runtimeId}/builds?limit=${limit}`,
  );
}

export function adminLatestBuild(
  runtimeId: string,
): Promise<ApiResponse<ComputeBuild>> {
  return fetchComputeApi<ComputeBuild>(
    `/compute/runtimes/${runtimeId}/builds/latest`,
  );
}

export function adminRuntimeBuildLogs(
  runtimeId: string,
): Promise<ApiResponse<BuildLogsResponse>> {
  return fetchComputeApi<BuildLogsResponse>(
    `/compute/runtimes/${runtimeId}/logs`,
  );
}

// Runtime versioning + Dockerfile editing ----------------------------------

export function adminListRuntimeVersions(
  runtimeId: string,
  limit = 50,
): Promise<ApiResponse<ComputeBuild[]>> {
  return fetchComputeApi<ComputeBuild[]>(
    `/compute/runtimes/${runtimeId}/versions?limit=${limit}`,
  );
}

export function adminActivateRuntimeVersion(
  runtimeId: string,
  buildId: string,
): Promise<ApiResponse<Runtime>> {
  return fetchComputeApi<Runtime>(
    `/compute/runtimes/${runtimeId}/versions/${buildId}/activate`,
    { method: "POST" },
  );
}

export function adminRebuildRuntimeVersion(
  runtimeId: string,
  buildId: string,
): Promise<ApiResponse<ComputeBuild>> {
  return fetchComputeApi<ComputeBuild>(
    `/compute/runtimes/${runtimeId}/versions/${buildId}/rebuild`,
    { method: "POST" },
  );
}

export function adminGetRuntimeDockerfile(
  runtimeId: string,
): Promise<ApiResponse<{ dockerfile: string }>> {
  return fetchComputeApi<{ dockerfile: string }>(
    `/compute/runtimes/${runtimeId}/dockerfile`,
  );
}

export function adminPutRuntimeDockerfile(
  runtimeId: string,
  payload: { dockerfile: string; rebuild: boolean; note?: string },
): Promise<ApiResponse<Runtime>> {
  return fetchComputeApi<Runtime>(
    `/compute/runtimes/${runtimeId}/dockerfile`,
    {
      method: "PUT",
      body: JSON.stringify(payload),
    },
  );
}

// Package bundles ----------------------------------------------------------

export function adminListPackages(): Promise<ApiResponse<PackageBundle[]>> {
  return fetchComputeApi<PackageBundle[]>("/compute/packages");
}

export function adminCreatePackage(
  payload: PackageBundleCreate,
): Promise<ApiResponse<PackageBundle>> {
  return fetchComputeApi<PackageBundle>("/compute/packages", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function adminGetPackage(
  packageId: string,
): Promise<ApiResponse<PackageBundle>> {
  return fetchComputeApi<PackageBundle>(`/compute/packages/${packageId}`);
}

export function adminUpdatePackage(
  packageId: string,
  payload: PackageBundleUpdate,
): Promise<ApiResponse<PackageBundle>> {
  return fetchComputeApi<PackageBundle>(`/compute/packages/${packageId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function adminDuplicatePackage(
  packageId: string,
): Promise<ApiResponse<PackageBundle>> {
  return fetchComputeApi<PackageBundle>(
    `/compute/packages/${packageId}/duplicate`,
    { method: "POST" },
  );
}

export function adminDeletePackage(
  packageId: string,
): Promise<ApiResponse<void>> {
  return fetchComputeApi<void>(`/compute/packages/${packageId}`, {
    method: "DELETE",
  });
}

// Git repos ----------------------------------------------------------------

export function adminListGitRepos(): Promise<ApiResponse<GitRepo[]>> {
  return fetchComputeApi<GitRepo[]>("/compute/git-repos");
}

export function adminCreateGitRepo(
  payload: GitRepoCreate,
): Promise<ApiResponse<GitRepo>> {
  return fetchComputeApi<GitRepo>("/compute/git-repos", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function adminUpdateGitRepo(
  repoId: string,
  payload: GitRepoUpdate,
): Promise<ApiResponse<GitRepo>> {
  return fetchComputeApi<GitRepo>(`/compute/git-repos/${repoId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function adminDeleteGitRepo(
  repoId: string,
): Promise<ApiResponse<void>> {
  return fetchComputeApi<void>(`/compute/git-repos/${repoId}`, {
    method: "DELETE",
  });
}

// Templates ----------------------------------------------------------------

export function adminListTemplates(): Promise<ApiResponse<Template[]>> {
  return fetchComputeApi<Template[]>("/compute/templates");
}

export function adminCreateTemplate(
  payload: TemplateCreate,
): Promise<ApiResponse<Template>> {
  return fetchComputeApi<Template>("/compute/templates", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function adminUpdateTemplate(
  templateId: string,
  payload: TemplateUpdate,
): Promise<ApiResponse<Template>> {
  return fetchComputeApi<Template>(`/compute/templates/${templateId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function adminDeleteTemplate(
  templateId: string,
): Promise<ApiResponse<void>> {
  return fetchComputeApi<void>(`/compute/templates/${templateId}`, {
    method: "DELETE",
  });
}

// Cluster + PyPI -----------------------------------------------------------

export function adminClusterMetrics(): Promise<ApiResponse<ClusterMetrics>> {
  return fetchComputeApi<ClusterMetrics>("/compute/cluster");
}

export function adminListStorageContainers(): Promise<
  ApiResponse<StorageContainersResponse>
> {
  return fetchComputeApi<StorageContainersResponse>("/compute/storage/containers");
}

export function adminPypiLookup(
  packageName: string,
): Promise<ApiResponse<PyPiLookupResponse>> {
  return fetchComputeApi<PyPiLookupResponse>(
    `/compute/pypi/${encodeURIComponent(packageName)}`,
  );
}
