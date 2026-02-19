/**
 * TypeScript types for the Health Monitor system.
 */

export type MonitorStatus = "passing" | "failing" | "unknown" | "paused";
export type MonitorEventResult = "pass" | "fail";
export type HealActionStatus = "success" | "failure" | "skipped";
export type SparklineBarStatus = "pass" | "fail" | "mixed" | "no_data";

export interface HealthMonitor {
  id: number;
  check_key: string;
  display_name: string;
  description: string | null;
  enabled: boolean;
  cron_expression: string;
  consecutive_failure_threshold: number;
  heal_cooldown_seconds: number;
  max_heals_per_hour: number;
  config_overrides: Record<string, unknown>;
  current_status: MonitorStatus;
  last_run_at: string | null;
  last_heal_at: string | null;
  consecutive_failures: number;
  heal_count_this_hour: number;
  created_at: string | null;
  updated_at: string | null;
}

export interface SparklineBar {
  bucket_start: string;
  pass_count: number;
  fail_count: number;
  total_checks: number;
  status: SparklineBarStatus;
}

export interface MonitorWithSparkline {
  monitor: HealthMonitor;
  sparkline: SparklineBar[];
  uptime_percentage: number | null;
}

export interface MonitorListResponse {
  monitors: MonitorWithSparkline[];
  summary: Record<string, number>;
}

export interface MonitorUpdateRequest {
  enabled?: boolean;
  cron_expression?: string;
  consecutive_failure_threshold?: number;
  heal_cooldown_seconds?: number;
  max_heals_per_hour?: number;
  config_overrides?: Record<string, unknown>;
}

export interface TriggerRunResponse {
  monitor_id: number;
  check_key: string;
  result: MonitorEventResult;
  message: string;
  duration_ms: number | null;
  pass_count: number;
  fail_count: number;
  details: Record<string, unknown>;
}

export interface HealLogEntry {
  id: number;
  monitor_id: number;
  attempted_at: string;
  action: string;
  status: HealActionStatus;
  details: Record<string, unknown>;
  error_message: string | null;
}

export interface HealLogResponse {
  entries: HealLogEntry[];
  total_count: number;
}

export interface ModuleHealthResponse {
  status: string;
  database: string;
  scheduler: { running: boolean };
}
