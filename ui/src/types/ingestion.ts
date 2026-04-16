/**
 * TypeScript types for Ingestion Scheduling
 */

import type { Job, JobSummary, ExecutionStatus, JobStatus } from "./scheduler";

// ============================================================================
// Scheduled Ingestion Types
// ============================================================================

export type IngestionSourceType = "api" | "file" | "directory" | "application";

/**
 * Configuration for application-based ingestion (e.g., Home Assistant)
 */
export interface ApplicationConfig {
  app_name: string;
  app_url: string;
  app_token: string;
  app_endpoint: "states" | "history";
  entity_filter?: string;
}

/**
 * Configuration for creating a scheduled ingestion job.
 * This is sent to POST /ingest/schedule
 */
export interface ScheduledIngestionCreate {
  // Job identification
  name: string;
  description?: string;

  // Schedule
  cron_expression: string;
  timezone?: string;

  // Ingestion source configuration
  source_type: IngestionSourceType;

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
  app_endpoint?: "states" | "history";
  entity_filter?: string;

  // Target configuration
  target_table: string;
  write_mode?: "append" | "overwrite";
  create_table?: boolean;
  normalize_columns?: boolean;

  // Scheduler settings
  tags?: string[];
  max_runtime_seconds?: number;
  retry_count?: number;
}

/**
 * Request for quick scheduling from server source config
 */
export interface QuickScheduleRequest {
  name: string;
  description?: string;
  cron_expression: string;
  timezone?: string;
  tags?: string[];

  // Source config (from ServerSourceIngestRequest)
  source_type: IngestionSourceType;
  source_path?: string;
  file_pattern?: string;
  recursive?: boolean;
  source_url?: string;
  headers?: Record<string, string>;
  json_path?: string;
  timeout?: number;

  // Application source fields
  app_name?: string;
  app_url?: string;
  app_token?: string;
  app_endpoint?: "states" | "history";
  entity_filter?: string;

  // Target
  target_table: string;
  write_mode?: "append" | "overwrite";
  create_table?: boolean;
  normalize_columns?: boolean;
}

/**
 * Filters for listing scheduled ingestions
 */
export interface ScheduledIngestionListFilters {
  source_type?: IngestionSourceType;
  target_table?: string;
  status?: JobStatus;
  search?: string;
  page?: number;
  limit?: number;
}

/**
 * A scheduled ingestion job (extends Job with typed config)
 */
export interface ScheduledIngestion extends JobSummary {
  config: {
    source_type: IngestionSourceType;
    source_url?: string;
    headers?: Record<string, string>;
    json_path?: string;
    timeout?: number;
    source_path?: string;
    file_pattern?: string;
    recursive?: boolean;
    app_name?: string;
    app_url?: string;
    app_endpoint?: string;
    entity_filter?: string;
    target_table: string;
    write_mode: "append" | "overwrite";
    create_table: boolean;
    normalize_columns: boolean;
  };
  max_runtime_seconds: number;
  retry_count: number;
  retry_delay_seconds: number;
  timeout_seconds: number;
}

// ============================================================================
// UI Helper Types
// ============================================================================

/**
 * Source type options for the UI
 */
export interface SourceTypeOption {
  value: IngestionSourceType;
  label: string;
  description: string;
  icon: string;
}

export const SOURCE_TYPE_OPTIONS: SourceTypeOption[] = [
  {
    value: "api",
    label: "API",
    description: "Fetch data from an HTTP API endpoint",
    icon: "Globe",
  },
  {
    value: "file",
    label: "File",
    description: "Read data from a server file",
    icon: "File",
  },
  {
    value: "directory",
    label: "Directory",
    description: "Scan and read files from a directory",
    icon: "FolderSearch",
  },
  {
    value: "application",
    label: "Application",
    description: "Connect to an application like Home Assistant",
    icon: "AppWindow",
  },
];

/**
 * Common cron presets for scheduled ingestion
 */
export interface CronPreset {
  label: string;
  expression: string;
  description: string;
}

export const INGESTION_CRON_PRESETS: CronPreset[] = [
  { label: "Every Hour", expression: "0 * * * *", description: "At minute 0 of every hour" },
  { label: "Every 6 Hours", expression: "0 */6 * * *", description: "Every 6 hours at minute 0" },
  { label: "Daily at Midnight", expression: "0 0 * * *", description: "Every day at 00:00" },
  { label: "Daily at 6 AM", expression: "0 6 * * *", description: "Every day at 06:00" },
  { label: "Daily at Noon", expression: "0 12 * * *", description: "Every day at 12:00" },
  { label: "Twice Daily", expression: "0 6,18 * * *", description: "At 06:00 and 18:00" },
  { label: "Weekly Sunday", expression: "0 0 * * 0", description: "Every Sunday at 00:00" },
  { label: "Weekly Monday", expression: "0 0 * * 1", description: "Every Monday at 00:00" },
  { label: "Monthly", expression: "0 0 1 * *", description: "1st of every month at 00:00" },
];

/**
 * Common timezones for UI selection
 */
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
