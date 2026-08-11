/**
 * API client for the Infrastructure Management module.
 */

import type {
  InfrastructureStatus,
  StackListResponse,
  ContainerListResponse,
  ContainerDetails,
  ContainerStats,
  ContainerLogsResponse,
  ContainerActionResponse,
  StackActionResponse,
  ProtectedContainersResponse,
  K8sNamespaceListResponse,
  K8sNodeListResponse,
  NodeStorageResponse,
  K8sDeploymentListResponse,
  K8sPodListResponse,
  K8sPodDetails,
  K8sPodLogsResponse,
} from "@/types/infrastructure";

import { getAuthToken } from "./client";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

/**
 * Generic fetch wrapper with authentication.
 */
async function fetchInfrastructureApi<T>(
  endpoint: string,
  options?: RequestInit
): Promise<{ data?: T; error?: string }> {
  try {
    const token = getAuthToken();
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
    };

    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    }

    const response = await fetch(`${API_BASE}${endpoint}`, {
      ...options,
      headers: {
        ...headers,
        ...options?.headers,
      },
    });

    if (!response.ok) {
      const error = await response.text();
      return { error: error || `HTTP ${response.status}` };
    }

    const data = await response.json();
    return { data };
  } catch (error) {
    return { error: String(error) };
  }
}

// ============================================================================
// Status
// ============================================================================

/**
 * Get infrastructure module status.
 * This endpoint is public (no auth required).
 */
export async function getInfrastructureStatus(): Promise<{
  data?: InfrastructureStatus;
  error?: string;
}> {
  return fetchInfrastructureApi<InfrastructureStatus>("/infrastructure/status");
}

// ============================================================================
// Stacks
// ============================================================================

/**
 * List Docker Compose stacks.
 * Requires super_admin access.
 */
export async function listStacks(): Promise<{
  data?: StackListResponse;
  error?: string;
}> {
  return fetchInfrastructureApi<StackListResponse>("/infrastructure/stacks");
}

// ============================================================================
// Containers
// ============================================================================

/**
 * List all Docker containers.
 * Requires super_admin access.
 */
export async function listContainers(params?: {
  stack?: string;
  status?: string;
  all?: boolean;
}): Promise<{ data?: ContainerListResponse; error?: string }> {
  const searchParams = new URLSearchParams();
  if (params?.stack) searchParams.set("stack", params.stack);
  if (params?.status) searchParams.set("status", params.status);
  if (params?.all !== undefined) searchParams.set("all", String(params.all));

  const query = searchParams.toString();
  return fetchInfrastructureApi<ContainerListResponse>(
    `/infrastructure/containers${query ? `?${query}` : ""}`
  );
}

/**
 * Get detailed information about a specific container.
 * Requires super_admin access.
 */
export async function getContainer(containerId: string): Promise<{
  data?: ContainerDetails;
  error?: string;
}> {
  return fetchInfrastructureApi<ContainerDetails>(
    `/infrastructure/containers/${encodeURIComponent(containerId)}`
  );
}

/**
 * Get live resource statistics for a container.
 * Requires super_admin access.
 */
export async function getContainerStats(containerId: string): Promise<{
  data?: ContainerStats;
  error?: string;
}> {
  return fetchInfrastructureApi<ContainerStats>(
    `/infrastructure/containers/${encodeURIComponent(containerId)}/stats`
  );
}

/**
 * Get container logs.
 * Requires super_admin access.
 */
export async function getContainerLogs(
  containerId: string,
  params?: {
    tail?: number;
    timestamps?: boolean;
  }
): Promise<{ data?: ContainerLogsResponse; error?: string }> {
  const searchParams = new URLSearchParams();
  if (params?.tail) searchParams.set("tail", String(params.tail));
  if (params?.timestamps !== undefined)
    searchParams.set("timestamps", String(params.timestamps));

  const query = searchParams.toString();
  return fetchInfrastructureApi<ContainerLogsResponse>(
    `/infrastructure/containers/${encodeURIComponent(containerId)}/logs${query ? `?${query}` : ""}`
  );
}

// ============================================================================
// Container Control (Phase 2)
// ============================================================================

/**
 * Get list of protected containers.
 * Protected containers cannot be controlled via the UI.
 * Requires super_admin access.
 */
export async function getProtectedContainers(): Promise<{
  data?: ProtectedContainersResponse;
  error?: string;
}> {
  return fetchInfrastructureApi<ProtectedContainersResponse>(
    "/infrastructure/protected-containers"
  );
}

/**
 * Start a stopped container.
 * Requires super_admin access.
 */
export async function startContainer(
  containerId: string
): Promise<{ data?: ContainerActionResponse; error?: string }> {
  return fetchInfrastructureApi<ContainerActionResponse>(
    `/infrastructure/containers/${encodeURIComponent(containerId)}/start`,
    { method: "POST" }
  );
}

/**
 * Stop a running container.
 * Requires super_admin access.
 */
export async function stopContainer(
  containerId: string,
  timeout?: number
): Promise<{ data?: ContainerActionResponse; error?: string }> {
  const searchParams = new URLSearchParams();
  if (timeout !== undefined) searchParams.set("timeout", String(timeout));

  const query = searchParams.toString();
  return fetchInfrastructureApi<ContainerActionResponse>(
    `/infrastructure/containers/${encodeURIComponent(containerId)}/stop${query ? `?${query}` : ""}`,
    { method: "POST" }
  );
}

/**
 * Restart a container.
 * Requires super_admin access.
 */
export async function restartContainer(
  containerId: string,
  timeout?: number
): Promise<{ data?: ContainerActionResponse; error?: string }> {
  const searchParams = new URLSearchParams();
  if (timeout !== undefined) searchParams.set("timeout", String(timeout));

  const query = searchParams.toString();
  return fetchInfrastructureApi<ContainerActionResponse>(
    `/infrastructure/containers/${encodeURIComponent(containerId)}/restart${query ? `?${query}` : ""}`,
    { method: "POST" }
  );
}

/**
 * Restart all containers in a stack sequentially.
 * Requires super_admin access.
 */
export async function restartStack(
  stackName: string,
  timeout?: number
): Promise<{ data?: StackActionResponse; error?: string }> {
  const searchParams = new URLSearchParams();
  if (timeout !== undefined) searchParams.set("timeout", String(timeout));

  const query = searchParams.toString();
  return fetchInfrastructureApi<StackActionResponse>(
    `/infrastructure/stacks/${encodeURIComponent(stackName)}/restart${query ? `?${query}` : ""}`,
    { method: "POST" }
  );
}

// ============================================================================
// Kubernetes mode
// ============================================================================

export async function listK8sNamespaces(): Promise<{
  data?: K8sNamespaceListResponse;
  error?: string;
}> {
  return fetchInfrastructureApi<K8sNamespaceListResponse>("/infrastructure/namespaces");
}

export async function listK8sNodes(): Promise<{
  data?: K8sNodeListResponse;
  error?: string;
}> {
  return fetchInfrastructureApi<K8sNodeListResponse>("/infrastructure/nodes");
}

export async function getNodesStorage(): Promise<{
  data?: NodeStorageResponse;
  error?: string;
}> {
  return fetchInfrastructureApi<NodeStorageResponse>("/infrastructure/nodes/storage");
}

export async function listK8sDeployments(params?: {
  namespace?: string;
}): Promise<{ data?: K8sDeploymentListResponse; error?: string }> {
  const sp = new URLSearchParams();
  if (params?.namespace) sp.set("namespace", params.namespace);
  const query = sp.toString();
  return fetchInfrastructureApi<K8sDeploymentListResponse>(
    `/infrastructure/deployments${query ? `?${query}` : ""}`
  );
}

export async function listK8sPods(params?: {
  namespace?: string;
  status?: string;
}): Promise<{ data?: K8sPodListResponse; error?: string }> {
  const sp = new URLSearchParams();
  if (params?.namespace) sp.set("namespace", params.namespace);
  if (params?.status) sp.set("status", params.status);
  const query = sp.toString();
  return fetchInfrastructureApi<K8sPodListResponse>(
    `/infrastructure/pods${query ? `?${query}` : ""}`
  );
}

export async function getK8sPod(
  namespace: string,
  name: string
): Promise<{ data?: K8sPodDetails; error?: string }> {
  return fetchInfrastructureApi<K8sPodDetails>(
    `/infrastructure/pods/${encodeURIComponent(namespace)}/${encodeURIComponent(name)}`
  );
}

export async function getK8sPodLogs(
  namespace: string,
  name: string,
  params?: {
    container?: string;
    tail?: number;
    timestamps?: boolean;
    previous?: boolean;
  }
): Promise<{ data?: K8sPodLogsResponse; error?: string }> {
  const sp = new URLSearchParams();
  if (params?.container) sp.set("container", params.container);
  if (params?.tail !== undefined) sp.set("tail", String(params.tail));
  if (params?.timestamps !== undefined) sp.set("timestamps", String(params.timestamps));
  if (params?.previous !== undefined) sp.set("previous", String(params.previous));
  const query = sp.toString();
  return fetchInfrastructureApi<K8sPodLogsResponse>(
    `/infrastructure/pods/${encodeURIComponent(namespace)}/${encodeURIComponent(name)}/logs${query ? `?${query}` : ""}`
  );
}
