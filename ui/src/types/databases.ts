/**
 * Database status and health types.
 * These types mirror the backend models in models/databases.py
 */

// ============================================================================
// Enums
// ============================================================================

export type DatabaseStatus = "online" | "offline" | "degraded";

export type OverallStatus = "healthy" | "degraded" | "unhealthy";

// ============================================================================
// Database Models
// ============================================================================

export interface DatabaseMetrics {
  version: string | null;
  uptime_seconds: number | null;
  active_connections: number | null;
  max_connections: number | null;
  database_size_bytes: number | null;
  database_size_formatted: string | null;
  tables_count: number | null;
}

export interface DatabaseInfo {
  id: string;
  name: string;
  role: string;
  host: string;
  port: number;
  database: string;
  status: DatabaseStatus;
  connection_time_ms: number | null;
  metrics: DatabaseMetrics | null;
  error: string | null;
}

export interface DatabaseStatusResponse {
  databases: DatabaseInfo[];
  overall_status: OverallStatus;
  checked_at: string;
}

// ============================================================================
// Backup Types
// ============================================================================

export type BackupRunStatus = "running" | "succeeded" | "failed";

export interface BackupRun {
  name: string;
  status: BackupRunStatus;
  manual: boolean;
  started_at: string | null;
  finished_at: string | null;
}

export interface BackupStatusResponse {
  available: boolean;
  reason: string | null;
  schedule: string | null;
  time_zone: string | null;
  suspended: boolean;
  last_success_at: string | null;
  runs: BackupRun[];
}
