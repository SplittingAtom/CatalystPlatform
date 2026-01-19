/**
 * TypeScript types for Configuration Management API (v2)
 */

// ============================================================================
// Configuration Types
// ============================================================================

export interface ConfigItem {
  id: number;
  config_key: string;
  config_value: unknown;
  environment: string;
  version: number;
  description: string | null;
  is_secret: boolean;
  created_at: string;
  updated_at: string;
}

export interface ConfigCreate {
  config_key: string;
  config_value: unknown;
  environment?: string;
  description?: string;
  is_secret?: boolean;
}

export interface ConfigUpdate {
  config_value: unknown;
  description?: string;
  change_reason?: string;
}

export interface ConfigRollbackRequest {
  version: number;
  reason?: string;
}

export interface ConfigListResponse {
  configs: ConfigItem[];
  total: number;
  environment: string;
}

// ============================================================================
// Configuration History Types
// ============================================================================

export interface ConfigHistoryItem {
  id: number;
  config_key: string;
  config_value: unknown;
  version: number;
  environment: string;
  change_type: "create" | "update" | "delete" | "rollback";
  changed_by: string;
  changed_at: string;
  change_reason: string | null;
  previous_value: unknown | null;
}

// ============================================================================
// Feature Flag Types
// ============================================================================

export interface FeatureFlag {
  id: number;
  flag_key: string;
  enabled: boolean;
  description: string | null;
  metadata: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
}

export interface FeatureFlagCreate {
  flag_key: string;
  enabled?: boolean;
  description?: string;
  metadata?: Record<string, unknown>;
}

export interface FeatureFlagUpdate {
  enabled?: boolean;
  description?: string;
  metadata?: Record<string, unknown>;
}

export interface FeatureFlagListResponse {
  flags: FeatureFlag[];
  total: number;
}

// ============================================================================
// Audit Log Types
// ============================================================================

export interface AuditLogItem {
  id: number;
  entity_type: string;
  entity_key: string;
  action: "create" | "read" | "update" | "delete" | "rollback" | "toggle";
  old_value: unknown | null;
  new_value: unknown | null;
  actor: string;
  actor_ip: string | null;
  performed_at: string;
  metadata: Record<string, unknown> | null;
}

export interface AuditLogListResponse {
  logs: AuditLogItem[];
  total: number;
  limit: number;
  offset: number;
}

// ============================================================================
// Status Types
// ============================================================================

export interface ConfigStatus {
  db_available: boolean;
  db_backend: string;
  cache_entries: number;
  cache_ttl: number;
  environment: string;
  config_count: number;
  flag_count: number;
}

export interface ReloadResponse {
  success: boolean;
  message: string;
  invalidated_keys: string[] | null;
}
