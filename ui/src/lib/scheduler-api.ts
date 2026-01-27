/**
 * API client for Scheduler module
 */

import { getAuthToken } from "./api";
import type {
  Job,
  JobCreate,
  JobUpdate,
  JobListFilters,
  JobListResponse,
  JobExecution,
  ExecutionListFilters,
  ExecutionListResponse,
  SchedulerState,
  SchedulerHealth,
  CronValidation,
  CronNextRuns,
  IngestionJobConfig,
  IngestionConfigValidation,
  IngestionTestResult,
} from "@/types/scheduler";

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
 * Generic fetch wrapper for Scheduler API
 */
async function fetchSchedulerApi<T>(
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
// Health & State
// ============================================================================

/**
 * Check Scheduler module health
 */
export async function getSchedulerHealth(): Promise<ApiResponse<SchedulerHealth>> {
  return fetchSchedulerApi<SchedulerHealth>("/scheduler/health");
}

/**
 * Get global scheduler state
 */
export async function getSchedulerState(): Promise<ApiResponse<SchedulerState>> {
  return fetchSchedulerApi<SchedulerState>("/scheduler/state");
}

/**
 * Pause the global scheduler
 */
export async function pauseScheduler(
  reason?: string
): Promise<ApiResponse<SchedulerState>> {
  const params = reason ? `?reason=${encodeURIComponent(reason)}` : "";
  return fetchSchedulerApi<SchedulerState>(`/scheduler/pause${params}`, {
    method: "POST",
  });
}

/**
 * Resume the global scheduler
 */
export async function resumeScheduler(): Promise<ApiResponse<SchedulerState>> {
  return fetchSchedulerApi<SchedulerState>("/scheduler/resume", {
    method: "POST",
  });
}

// ============================================================================
// Cron Helpers
// ============================================================================

/**
 * Validate a cron expression
 */
export async function validateCron(
  expression: string
): Promise<ApiResponse<CronValidation>> {
  const params = new URLSearchParams({ expression });
  return fetchSchedulerApi<CronValidation>(`/scheduler/cron/validate?${params}`);
}

/**
 * Get human-readable cron description
 */
export async function describeCron(
  expression: string
): Promise<ApiResponse<{ expression: string; description: string }>> {
  const params = new URLSearchParams({ expression });
  return fetchSchedulerApi<{ expression: string; description: string }>(
    `/scheduler/cron/describe?${params}`
  );
}

/**
 * Get next scheduled run times for a cron expression
 */
export async function getCronNextRuns(
  expression: string,
  timezone: string = "UTC",
  count: number = 5
): Promise<ApiResponse<CronNextRuns>> {
  const params = new URLSearchParams({
    expression,
    timezone,
    count: String(count),
  });
  return fetchSchedulerApi<CronNextRuns>(`/scheduler/cron/next?${params}`);
}

// ============================================================================
// Job CRUD
// ============================================================================

/**
 * List scheduled jobs with filters
 */
export async function listJobs(
  filters?: Partial<JobListFilters>
): Promise<ApiResponse<JobListResponse>> {
  const searchParams = new URLSearchParams();

  if (filters?.job_type) {
    searchParams.set("job_type", filters.job_type);
  }
  if (filters?.status) {
    searchParams.set("status", filters.status);
  }
  if (filters?.tags && filters.tags.length > 0) {
    searchParams.set("tags", filters.tags.join(","));
  }
  if (filters?.search) {
    searchParams.set("search", filters.search);
  }
  if (filters?.page) {
    searchParams.set("page", String(filters.page));
  }
  if (filters?.limit) {
    searchParams.set("limit", String(filters.limit));
  }
  if (filters?.sort_by) {
    searchParams.set("sort_by", filters.sort_by);
  }
  if (filters?.sort_order) {
    searchParams.set("sort_order", filters.sort_order);
  }

  const query = searchParams.toString();
  return fetchSchedulerApi<JobListResponse>(
    `/scheduler/jobs${query ? `?${query}` : ""}`
  );
}

/**
 * Create a new scheduled job
 */
export async function createJob(job: JobCreate): Promise<ApiResponse<Job>> {
  return fetchSchedulerApi<Job>("/scheduler/jobs", {
    method: "POST",
    body: JSON.stringify(job),
  });
}

/**
 * Get a job by ID
 */
export async function getJob(jobId: string): Promise<ApiResponse<Job>> {
  return fetchSchedulerApi<Job>(`/scheduler/jobs/${jobId}`);
}

/**
 * Update a job
 */
export async function updateJob(
  jobId: string,
  update: JobUpdate
): Promise<ApiResponse<Job>> {
  return fetchSchedulerApi<Job>(`/scheduler/jobs/${jobId}`, {
    method: "PUT",
    body: JSON.stringify(update),
  });
}

/**
 * Delete a job
 */
export async function deleteJob(
  jobId: string
): Promise<ApiResponse<{ success: boolean; message: string }>> {
  return fetchSchedulerApi<{ success: boolean; message: string }>(
    `/scheduler/jobs/${jobId}`,
    { method: "DELETE" }
  );
}

// ============================================================================
// Job Status Operations
// ============================================================================

/**
 * Enable a job
 */
export async function enableJob(jobId: string): Promise<ApiResponse<Job>> {
  return fetchSchedulerApi<Job>(`/scheduler/jobs/${jobId}/enable`, {
    method: "POST",
  });
}

/**
 * Pause a job
 */
export async function pauseJob(jobId: string): Promise<ApiResponse<Job>> {
  return fetchSchedulerApi<Job>(`/scheduler/jobs/${jobId}/pause`, {
    method: "POST",
  });
}

/**
 * Disable a job
 */
export async function disableJob(jobId: string): Promise<ApiResponse<Job>> {
  return fetchSchedulerApi<Job>(`/scheduler/jobs/${jobId}/disable`, {
    method: "POST",
  });
}

/**
 * Manually trigger a job execution
 */
export async function triggerJob(
  jobId: string
): Promise<ApiResponse<JobExecution>> {
  return fetchSchedulerApi<JobExecution>(`/scheduler/jobs/${jobId}/trigger`, {
    method: "POST",
  });
}

// ============================================================================
// Execution Operations
// ============================================================================

/**
 * Get executions for a specific job
 */
export async function getJobExecutions(
  jobId: string,
  limit?: number
): Promise<ApiResponse<JobExecution[]>> {
  const params = limit ? `?limit=${limit}` : "";
  return fetchSchedulerApi<JobExecution[]>(
    `/scheduler/jobs/${jobId}/executions${params}`
  );
}

/**
 * List all executions with filters
 */
export async function listExecutions(
  filters?: Partial<ExecutionListFilters>
): Promise<ApiResponse<ExecutionListResponse>> {
  const searchParams = new URLSearchParams();

  if (filters?.job_id) {
    searchParams.set("job_id", filters.job_id);
  }
  if (filters?.status) {
    searchParams.set("status", filters.status);
  }
  if (filters?.trigger_type) {
    searchParams.set("trigger_type", filters.trigger_type);
  }
  if (filters?.page) {
    searchParams.set("page", String(filters.page));
  }
  if (filters?.limit) {
    searchParams.set("limit", String(filters.limit));
  }

  const query = searchParams.toString();
  return fetchSchedulerApi<ExecutionListResponse>(
    `/scheduler/executions${query ? `?${query}` : ""}`
  );
}

/**
 * Get a specific execution by ID
 */
export async function getExecution(
  executionId: string
): Promise<ApiResponse<JobExecution>> {
  return fetchSchedulerApi<JobExecution>(`/scheduler/executions/${executionId}`);
}

/**
 * Cancel a pending or running execution
 */
export async function cancelExecution(
  executionId: string
): Promise<ApiResponse<JobExecution>> {
  return fetchSchedulerApi<JobExecution>(
    `/scheduler/executions/${executionId}/cancel`,
    { method: "POST" }
  );
}

// ============================================================================
// Ingestion Config Validation
// ============================================================================

/**
 * Validate an ingestion job configuration
 */
export async function validateIngestionConfig(
  config: Partial<IngestionJobConfig>
): Promise<ApiResponse<IngestionConfigValidation>> {
  return fetchSchedulerApi<IngestionConfigValidation>(
    "/scheduler/jobs/ingestion/validate",
    {
      method: "POST",
      body: JSON.stringify(config),
    }
  );
}

/**
 * Test an ingestion source and preview data without saving
 */
export async function testIngestionSource(
  config: Partial<IngestionJobConfig>,
  limit: number = 10
): Promise<ApiResponse<IngestionTestResult>> {
  return fetchSchedulerApi<IngestionTestResult>(
    `/scheduler/jobs/ingestion/test?limit=${limit}`,
    {
      method: "POST",
      body: JSON.stringify(config),
    }
  );
}
