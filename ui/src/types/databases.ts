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
// Backup/Restore Types
// ============================================================================

export interface BackupInfo {
  filename: string;
  database_id: string;
  database_name: string;
  created_at: string;
  size_bytes: number;
  size_formatted: string;
}

export interface BackupListResponse {
  backups: BackupInfo[];
  total: number;
  backup_dir: string;
}

export interface BackupCreateResponse {
  success: boolean;
  backup: BackupInfo | null;
  error: string | null;
  duration_seconds: number;
}

export interface RestoreResponse {
  success: boolean;
  message: string;
  error: string | null;
  duration_seconds: number;
}
