/**
 * TypeScript types for Reactor module
 */

// ============================================================================
// Enums
// ============================================================================

export type ReactorStatus = "active" | "draining" | "offline" | "unhealthy";

export type WorkloadStatus =
  | "pending"
  | "dispatched"
  | "running"
  | "success"
  | "failed"
  | "timeout"
  | "cancelled";

export type WorkloadPriority = "low" | "normal" | "high" | "critical";

// ============================================================================
// Reactor Models
// ============================================================================

export interface ReactorCapabilities {
  job_types: string[];
  max_concurrent_jobs: number;
  max_memory_mb: number;
  has_gpu: boolean;
  tags: string[];
}

export interface ReactorSummary {
  id: string;
  reactor_id: string;
  name: string;
  endpoint: string;
  status: ReactorStatus;
  current_jobs: number;
  jobs_completed: number;
  jobs_failed: number;
  last_heartbeat_at: string | null;
}

export interface Reactor {
  id: string;
  reactor_id: string;
  name: string;
  endpoint: string;
  status: ReactorStatus;
  capabilities: ReactorCapabilities;
  version: string | null;
  last_heartbeat_at: string | null;
  current_jobs: number;
  memory_used_mb: number | null;
  cpu_percent: number | null;
  jobs_completed: number;
  jobs_failed: number;
  consecutive_failures: number;
  api_token?: string;
  registered_at: string;
  updated_at: string;
}

// ============================================================================
// Workload Models
// ============================================================================

export interface WorkloadInput {
  type: string;
  source?: string;
  data?: Record<string, unknown>;
  filters?: Record<string, unknown>;
  columns?: string[];
  limit?: number;
}

export interface WorkloadOutput {
  type: string;
  target?: string;
  mode: string;
}

export interface WorkloadSummary {
  id: string;
  workload_id: string;
  reactor_id: string | null;
  reactor_name: string | null;
  status: WorkloadStatus;
  job_type: string;
  priority: string;
  progress_percent: number;
  created_at: string;
  duration_ms: number | null;
}

export interface Workload {
  id: string;
  workload_id: string;
  execution_id: string | null;
  reactor_id: string | null;
  reactor_name: string | null;
  status: WorkloadStatus;
  job_type: string;
  priority: string;
  input: WorkloadInput;
  operations: Record<string, unknown>[];
  output: WorkloadOutput;
  created_at: string;
  dispatched_at: string | null;
  started_at: string | null;
  completed_at: string | null;
  timeout_at: string | null;
  duration_ms: number | null;
  result: Record<string, unknown> | null;
  error: { code: string; message: string; details?: unknown } | null;
  metrics: Record<string, unknown> | null;
  progress_percent: number;
  rows_processed: number;
  current_operation: string | null;
  retry_count: number;
  max_retries: number;
}

// ============================================================================
// List/Filter Models
// ============================================================================

export interface ReactorListFilters {
  status?: ReactorStatus;
  has_capacity?: boolean;
}

export interface ReactorListResponse {
  reactors: ReactorSummary[];
  total: number;
  active_count: number;
  total_capacity: number;
  current_load: number;
}

export interface WorkloadListFilters {
  status?: WorkloadStatus;
  reactor_id?: string;
  job_type?: string;
  page?: number;
  limit?: number;
}

export interface WorkloadListResponse {
  workloads: WorkloadSummary[];
  total: number;
  page: number;
  limit: number;
  has_more: boolean;
}

// ============================================================================
// Health Models
// ============================================================================

export interface ReactorHealth {
  status: string;
  total_reactors: number;
  active_reactors: number;
  total_capacity: number;
  current_load: number;
  pending_workloads: number;
  running_workloads: number;
}
