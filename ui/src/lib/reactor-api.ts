/**
 * API client for Reactor module
 */

import { getAuthToken } from "./api";
import type {
  Reactor,
  ReactorListFilters,
  ReactorListResponse,
  ReactorHealth,
  Workload,
  WorkloadListFilters,
  WorkloadListResponse,
  WorkloadLogEntry,
  WorkloadLogFilter,
  WorkloadLogList,
  WorkloadLogStats,
} from "@/types/reactor";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export interface ApiResponse<T> {
  data?: T;
  error?: string;
}

/**
 * Get headers for API requests including auth token
 */
function getHeaders(): HeadersInit {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };

  const authToken = getAuthToken();
  if (authToken) {
    headers["Authorization"] = `Bearer ${authToken}`;
  }

  return headers;
}

/**
 * Generic fetch wrapper for Reactor API
 */
async function fetchReactorApi<T>(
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
      const error = await response.text();
      try {
        const parsed = JSON.parse(error);
        return { error: parsed.detail || `HTTP ${response.status}` };
      } catch {
        return { error: error || `HTTP ${response.status}` };
      }
    }

    const data = await response.json();
    return { data };
  } catch (error) {
    return { error: String(error) };
  }
}

// ============================================================================
// Health
// ============================================================================

/**
 * Get reactor subsystem health
 */
export async function getReactorHealth(): Promise<ApiResponse<ReactorHealth>> {
  return fetchReactorApi<ReactorHealth>("/reactors/health");
}

// ============================================================================
// Reactor CRUD
// ============================================================================

/**
 * List all reactors with optional filters
 */
export async function listReactors(
  filters?: Partial<ReactorListFilters>
): Promise<ApiResponse<ReactorListResponse>> {
  const searchParams = new URLSearchParams();

  if (filters?.status) {
    searchParams.set("status", filters.status);
  }
  if (filters?.has_capacity !== undefined) {
    searchParams.set("has_capacity", String(filters.has_capacity));
  }

  const query = searchParams.toString();
  return fetchReactorApi<ReactorListResponse>(
    `/reactors${query ? `?${query}` : ""}`
  );
}

/**
 * Get a single reactor by ID
 */
export async function getReactor(
  reactorId: string
): Promise<ApiResponse<Reactor>> {
  return fetchReactorApi<Reactor>(`/reactors/${reactorId}`);
}

/**
 * Drain a reactor (stop accepting new workloads)
 */
export async function drainReactor(
  reactorId: string
): Promise<ApiResponse<{ status: string; reactor_id: string }>> {
  return fetchReactorApi<{ status: string; reactor_id: string }>(
    `/reactors/${reactorId}/drain`,
    { method: "POST" }
  );
}

/**
 * Deregister a reactor
 */
export async function deregisterReactor(
  reactorId: string,
  permanent: boolean = false
): Promise<ApiResponse<{ status: string; reactor_id: string }>> {
  const params = permanent ? "?permanent=true" : "";
  return fetchReactorApi<{ status: string; reactor_id: string }>(
    `/reactors/${reactorId}${params}`,
    { method: "DELETE" }
  );
}

// ============================================================================
// Workload Operations
// ============================================================================

/**
 * List workloads with optional filters
 */
export async function listWorkloads(
  filters?: Partial<WorkloadListFilters>
): Promise<ApiResponse<WorkloadListResponse>> {
  const searchParams = new URLSearchParams();

  if (filters?.status) {
    searchParams.set("status", filters.status);
  }
  if (filters?.reactor_id) {
    searchParams.set("reactor_id", filters.reactor_id);
  }
  if (filters?.job_type) {
    searchParams.set("job_type", filters.job_type);
  }
  if (filters?.page) {
    searchParams.set("page", String(filters.page));
  }
  if (filters?.limit) {
    searchParams.set("limit", String(filters.limit));
  }

  const query = searchParams.toString();
  return fetchReactorApi<WorkloadListResponse>(
    `/reactors/workloads${query ? `?${query}` : ""}`
  );
}

/**
 * Get a single workload by ID
 */
export async function getWorkload(
  workloadId: string
): Promise<ApiResponse<Workload>> {
  return fetchReactorApi<Workload>(`/reactors/workloads/${workloadId}`);
}

/**
 * Dispatch a pending workload
 */
export async function dispatchWorkload(
  workloadId: string,
  reactorId?: string
): Promise<ApiResponse<Workload>> {
  const params = reactorId ? `?reactor_id=${reactorId}` : "";
  return fetchReactorApi<Workload>(
    `/reactors/workloads/${workloadId}/dispatch${params}`,
    { method: "POST" }
  );
}

/**
 * Cancel a workload
 */
export async function cancelWorkload(
  workloadId: string
): Promise<ApiResponse<{ status: string; workload_id: string }>> {
  return fetchReactorApi<{ status: string; workload_id: string }>(
    `/reactors/workloads/${workloadId}/cancel`,
    { method: "POST" }
  );
}

/**
 * Retry a failed workload
 */
export async function retryWorkload(
  workloadId: string
): Promise<ApiResponse<Workload>> {
  return fetchReactorApi<Workload>(
    `/reactors/workloads/${workloadId}/retry`,
    { method: "POST" }
  );
}

// ============================================================================
// Maintenance Operations
// ============================================================================

/**
 * Check for timed-out workloads
 */
export async function checkWorkloadTimeouts(): Promise<
  ApiResponse<{ timed_out: number }>
> {
  return fetchReactorApi<{ timed_out: number }>(
    "/reactors/maintenance/check-timeouts",
    { method: "POST" }
  );
}

/**
 * Mark unhealthy reactors
 */
export async function markUnhealthyReactors(
  timeoutSeconds: number = 90
): Promise<ApiResponse<{ marked_unhealthy: number }>> {
  return fetchReactorApi<{ marked_unhealthy: number }>(
    `/reactors/maintenance/mark-unhealthy?timeout_seconds=${timeoutSeconds}`,
    { method: "POST" }
  );
}

/**
 * Dispatch pending workloads
 */
export async function dispatchPendingWorkloads(
  maxDispatches: number = 10
): Promise<ApiResponse<{ dispatched: number; workload_ids: string[] }>> {
  return fetchReactorApi<{ dispatched: number; workload_ids: string[] }>(
    `/reactors/maintenance/dispatch-pending?max_dispatches=${maxDispatches}`,
    { method: "POST" }
  );
}

// ============================================================================
// Workload Logs
// ============================================================================

/**
 * List workload logs with filtering and pagination
 */
export async function listWorkloadLogs(
  filters?: Partial<WorkloadLogFilter>,
  page: number = 1,
  pageSize: number = 50,
  sortBy: string = "created_at",
  sortOrder: "asc" | "desc" = "desc"
): Promise<ApiResponse<WorkloadLogList>> {
  const searchParams = new URLSearchParams();

  if (filters?.user_id) {
    searchParams.set("user_id", filters.user_id);
  }
  if (filters?.module) {
    searchParams.set("module", filters.module);
  }
  if (filters?.workload_id) {
    searchParams.set("workload_id", filters.workload_id);
  }
  if (filters?.event_types && filters.event_types.length > 0) {
    searchParams.set("event_type", filters.event_types.join(","));
  }
  if (filters?.severities && filters.severities.length > 0) {
    searchParams.set("severity", filters.severities.join(","));
  }
  if (filters?.from_date) {
    searchParams.set("from_date", filters.from_date);
  }
  if (filters?.to_date) {
    searchParams.set("to_date", filters.to_date);
  }
  if (filters?.search) {
    searchParams.set("search", filters.search);
  }

  searchParams.set("page", String(page));
  searchParams.set("page_size", String(pageSize));
  searchParams.set("sort_by", sortBy);
  searchParams.set("sort_order", sortOrder);

  const query = searchParams.toString();
  return fetchReactorApi<WorkloadLogList>(
    `/reactors/workloads/logs${query ? `?${query}` : ""}`
  );
}

/**
 * Get logs for a specific workload
 */
export async function getWorkloadLogs(
  workloadId: string,
  limit: number = 100
): Promise<ApiResponse<WorkloadLogEntry[]>> {
  return fetchReactorApi<WorkloadLogEntry[]>(
    `/reactors/workloads/${workloadId}/logs?limit=${limit}`
  );
}

/**
 * Get workload log statistics
 */
export async function getWorkloadLogStats(
  filters?: Partial<WorkloadLogFilter>
): Promise<ApiResponse<WorkloadLogStats>> {
  const searchParams = new URLSearchParams();

  if (filters?.user_id) {
    searchParams.set("user_id", filters.user_id);
  }
  if (filters?.module) {
    searchParams.set("module", filters.module);
  }
  if (filters?.workload_id) {
    searchParams.set("workload_id", filters.workload_id);
  }
  if (filters?.event_types && filters.event_types.length > 0) {
    searchParams.set("event_type", filters.event_types.join(","));
  }
  if (filters?.severities && filters.severities.length > 0) {
    searchParams.set("severity", filters.severities.join(","));
  }
  if (filters?.from_date) {
    searchParams.set("from_date", filters.from_date);
  }
  if (filters?.to_date) {
    searchParams.set("to_date", filters.to_date);
  }
  if (filters?.search) {
    searchParams.set("search", filters.search);
  }

  const query = searchParams.toString();
  return fetchReactorApi<WorkloadLogStats>(
    `/reactors/workloads/logs/stats${query ? `?${query}` : ""}`
  );
}

/**
 * Clean up old workload logs
 */
export async function cleanupWorkloadLogs(
  retentionDays: number = 90
): Promise<
  ApiResponse<{
    logs_deleted: number;
    stats_created: number;
    retention_days: number;
  }>
> {
  return fetchReactorApi<{
    logs_deleted: number;
    stats_created: number;
    retention_days: number;
  }>(
    `/reactors/maintenance/cleanup-logs?retention_days=${retentionDays}`,
    { method: "POST" }
  );
}
