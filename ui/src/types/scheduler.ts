/**
 * TypeScript types for Scheduler module.
 */

// ============================================================================
// Enums
// ============================================================================

export type JobType = "pipeline" | "ingestion" | "query" | "script" | "fusion_compaction";

export type JobStatus = "enabled" | "paused" | "disabled";

export type ExecutionStatus =
  | "pending"
  | "running"
  | "success"
  | "failed"
  | "cancelled"
  | "timeout";

export type TriggerType = "scheduled" | "manual" | "dependency" | "api";

// ============================================================================
// Job Types
// ============================================================================

export interface JobSummary {
  id: string;
  name: string;
  description: string | null;
  job_type: JobType;
  cron_expression: string;
  timezone: string;
  status: JobStatus;
  tags: string[];
  owner_id: string | null;
  owner_name: string | null;
  owner_email: string | null;
  next_run_at: string | null;
  last_run_at: string | null;
  last_run_status: ExecutionStatus | null;
  run_count: number;
  success_count: number;
  failure_count: number;
  created_at: string;
  updated_at: string;
}

export interface Job extends JobSummary {
  config: Record<string, unknown>;
  max_runtime_seconds: number;
  retry_count: number;
  retry_delay_seconds: number;
  timeout_seconds: number;
}

export interface JobCreate {
  name: string;
  description?: string;
  job_type: JobType;
  cron_expression: string;
  timezone?: string;
  config?: Record<string, unknown>;
  max_runtime_seconds?: number;
  retry_count?: number;
  retry_delay_seconds?: number;
  timeout_seconds?: number;
  tags?: string[];
}

export interface JobUpdate {
  name?: string;
  description?: string;
  cron_expression?: string;
  timezone?: string;
  config?: Record<string, unknown>;
  max_runtime_seconds?: number;
  retry_count?: number;
  retry_delay_seconds?: number;
  timeout_seconds?: number;
  tags?: string[];
}

// ============================================================================
// Execution Types
// ============================================================================

export interface JobExecution {
  id: string;
  job_id: string;
  job_name: string | null;
  status: ExecutionStatus;
  trigger_type: TriggerType;
  triggered_by: string | null;
  triggered_by_name: string | null;
  started_at: string | null;
  completed_at: string | null;
  duration_ms: number | null;
  output: Record<string, unknown>;
  error_message: string | null;
  logs: string | null;
  retry_attempt: number;
  created_at: string;
}

// ============================================================================
// List Response Types
// ============================================================================

export interface JobListResponse {
  jobs: JobSummary[];
  total: number;
  page: number;
  limit: number;
  has_more: boolean;
}

export interface ExecutionListResponse {
  executions: JobExecution[];
  total: number;
  page: number;
  limit: number;
  has_more: boolean;
}

// ============================================================================
// Filter Types
// ============================================================================

export interface JobListFilters {
  job_type?: JobType;
  status?: JobStatus;
  tags?: string[];
  search?: string;
  page?: number;
  limit?: number;
  sort_by?: "updated" | "created" | "name" | "next_run";
  sort_order?: "asc" | "desc";
}

export interface ExecutionListFilters {
  job_id?: string;
  status?: ExecutionStatus;
  trigger_type?: TriggerType;
  page?: number;
  limit?: number;
}

// ============================================================================
// Scheduler State Types
// ============================================================================

export interface SchedulerState {
  is_paused: boolean;
  paused_at: string | null;
  paused_by: string | null;
  paused_by_name: string | null;
  pause_reason: string | null;
  updated_at: string;
}

export interface SchedulerHealth {
  status: string;
  database: string;
  feature_enabled: boolean;
  scheduler_paused: boolean;
  cron_scheduler_running: boolean;
  total_jobs: number;
  enabled_jobs: number;
  pending_executions: number;
  queue_depth: number;
  active_workers: number;
  jobs_last_hour: number;
}

// ============================================================================
// Cron Helper Types
// ============================================================================

export interface CronValidation {
  valid: boolean;
  expression: string;
  description: string | null;
  error: string | null;
}

export interface CronNextRuns {
  expression: string;
  timezone: string;
  next_runs: string[];
}

// ============================================================================
// Job Config Types (for different job types)
// ============================================================================

export interface PipelineJobConfig {
  session_id?: string;
  pipeline?: unknown;
  target_table?: string;
}

export interface IngestionJobConfig {
  source_type: "api" | "file" | "directory" | "application";
  // API source fields
  source_url?: string;
  headers?: Record<string, string>;
  json_path?: string;
  timeout?: number;
  // File/directory source fields
  source_path?: string;
  file_pattern?: string;
  recursive?: boolean;
  // Application source fields
  app_name?: string;
  app_url?: string;
  app_token?: string;
  app_endpoint?: string;
  entity_filter?: string;
  // Target configuration
  target_table: string;
  write_mode?: "append" | "overwrite";
  create_table?: boolean;
  normalize_columns?: boolean;
}

export interface IngestionConfigValidation {
  valid: boolean;
  config?: IngestionJobConfig;
  errors?: Array<{
    loc: (string | number)[];
    msg: string;
    type: string;
  }>;
}

export interface IngestionTestResult {
  success: boolean;
  source_type: string;
  row_count: number;
  columns: string[];
  preview_data?: Record<string, unknown[]>;
  files_found?: string[];
  error?: string;
}

export interface QueryJobConfig {
  sql: string;
  target_table?: string;
  append?: boolean;
}

export interface ScriptJobConfig {
  language: "python" | "sql";
  code: string;
  parameters?: Record<string, unknown>;
}

export type JobConfig =
  | PipelineJobConfig
  | IngestionJobConfig
  | QueryJobConfig
  | ScriptJobConfig;

// ============================================================================
// UI Helper Types
// ============================================================================

export interface JobTypeOption {
  value: JobType;
  label: string;
  description: string;
  icon: string;
}

export const JOB_TYPE_OPTIONS: JobTypeOption[] = [
  {
    value: "pipeline",
    label: "Pipeline",
    description: "Run a data transformation pipeline",
    icon: "GitBranch",
  },
  {
    value: "ingestion",
    label: "Ingestion",
    description: "Ingest data from files or APIs",
    icon: "Upload",
  },
  {
    value: "query",
    label: "Query",
    description: "Execute a SQL query",
    icon: "Search",
  },
  {
    value: "script",
    label: "Script",
    description: "Run a custom Python or SQL script",
    icon: "Code",
  },
  {
    value: "fusion_compaction",
    label: "Compaction",
    description: "Run table compaction and optimization",
    icon: "Cog",
  },
];

export const JOB_STATUS_COLORS: Record<JobStatus, string> = {
  enabled: "bg-green-500",
  paused: "bg-yellow-500",
  disabled: "bg-gray-500",
};

export const EXECUTION_STATUS_COLORS: Record<ExecutionStatus, string> = {
  pending: "bg-yellow-500",
  running: "bg-blue-500",
  success: "bg-green-500",
  failed: "bg-red-500",
  cancelled: "bg-gray-500",
  timeout: "bg-orange-500",
};

// Common cron presets
export interface CronPreset {
  label: string;
  expression: string;
  description: string;
}

export const CRON_PRESETS: CronPreset[] = [
  { label: "Every minute", expression: "* * * * *", description: "Runs every minute" },
  { label: "Every 5 minutes", expression: "*/5 * * * *", description: "Runs every 5 minutes" },
  { label: "Every 15 minutes", expression: "*/15 * * * *", description: "Runs every 15 minutes" },
  { label: "Every 30 minutes", expression: "*/30 * * * *", description: "Runs every 30 minutes" },
  { label: "Every hour", expression: "0 * * * *", description: "Runs at the start of every hour" },
  { label: "Every 6 hours", expression: "0 */6 * * *", description: "Runs every 6 hours" },
  { label: "Daily at midnight", expression: "0 0 * * *", description: "Runs daily at 00:00" },
  { label: "Daily at 6 AM", expression: "0 6 * * *", description: "Runs daily at 06:00" },
  { label: "Daily at noon", expression: "0 12 * * *", description: "Runs daily at 12:00" },
  { label: "Weekly on Monday", expression: "0 0 * * 1", description: "Runs every Monday at 00:00" },
  { label: "Monthly on 1st", expression: "0 0 1 * *", description: "Runs on the 1st of every month" },
];

// Common timezones
export const COMMON_TIMEZONES = [
  "UTC",
  "America/New_York",
  "America/Chicago",
  "America/Denver",
  "America/Los_Angeles",
  "Europe/London",
  "Europe/Paris",
  "Europe/Berlin",
  "Asia/Tokyo",
  "Asia/Shanghai",
  "Asia/Singapore",
  "Australia/Sydney",
];
