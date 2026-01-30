/**
 * TypeScript types for Analytics module
 */

import type { Dashboard, Chart } from "./bi";

// ============================================================================
// Enums
// ============================================================================

export type ShareAccessType = "view" | "interact" | "embed";

export type DashboardAccessLevel = "reader" | "contributor";

export type AnalyticsEventType =
  | "view_dashboard"
  | "view_chart"
  | "execute_query"
  | "export_csv"
  | "export_excel"
  | "share_create"
  | "share_view"
  | "filter_apply"
  | "cache_hit"
  | "cache_miss";

export type ExportFormat = "csv" | "excel";

// ============================================================================
// Cache Types
// ============================================================================

export interface CacheEntry {
  id: string;
  query_hash: string;
  dashboard_id: string | null;
  chart_id: string | null;
  table_identifiers: string[];
  created_at: string;
  expires_at: string;
  hit_count: number;
  last_hit_at: string | null;
  data_size_bytes: number | null;
}

export interface CacheStats {
  total_entries: number;
  total_size_bytes: number;
  total_hits: number;
  entries_by_dashboard: Record<string, number>;
  entries_by_chart: Record<string, number>;
  valkey_available: boolean;
  valkey_memory_used: string | null;
}

export interface CacheInvalidateRequest {
  tables?: string[];
  dashboard_id?: string;
  chart_id?: string;
}

export interface CacheInvalidateResponse {
  invalidated_count: number;
  message: string;
}

// ============================================================================
// Share Link Types
// ============================================================================

export interface ShareLinkCreate {
  dashboard_id?: string;
  chart_id?: string;
  access_type?: ShareAccessType;
  password?: string;
  expires_at?: string;
  allowed_filters?: string[];
}

export interface ShareLink {
  id: string;
  dashboard_id: string | null;
  chart_id: string | null;
  token: string;
  access_type: ShareAccessType;
  has_password: boolean;
  expires_at: string | null;
  allowed_filters: string[];
  view_count: number;
  created_by: string | null;
  created_at: string;
  url: string;
}

export interface ShareLinkVerifyRequest {
  password: string;
}

export interface ShareLinkVerifyResponse {
  valid: boolean;
  access_type?: ShareAccessType;
  dashboard_id?: string;
  chart_id?: string;
  allowed_filters?: string[];
}

export interface SharedContent {
  dashboard: Dashboard | null;
  chart: Chart | null;
  charts: Chart[];
  access_type: ShareAccessType;
  allowed_filters: string[];
}

// ============================================================================
// Dashboard Permission Types
// ============================================================================

export interface DashboardPermission {
  dashboard_id: string;
  group_id: string;
  group_name: string | null;
  access_level: DashboardAccessLevel;
  granted_by: string | null;
  granted_at: string;
}

export interface DashboardPermissionsResponse {
  dashboard_id: string;
  is_public: boolean;
  owner_id: string;
  permissions: DashboardPermission[];
}

export interface DashboardPermissionUpdate {
  is_public?: boolean;
  permissions?: Array<{
    group_id: string;
    access_level: DashboardAccessLevel;
  }>;
}

// ============================================================================
// Export Types
// ============================================================================

export interface ExportRequest {
  dashboard_id?: string;
  chart_id?: string;
  format?: ExportFormat;
  include_filters?: boolean;
  filter_values?: Record<string, unknown>;
}

// ============================================================================
// Usage Types
// ============================================================================

export interface UsageLogEntry {
  id: string;
  event_type: AnalyticsEventType;
  dashboard_id: string | null;
  chart_id: string | null;
  user_id: string | null;
  session_id: string | null;
  metadata: Record<string, unknown>;
  created_at: string;
}

export interface UsageStats {
  total_events: number;
  events_by_type: Record<string, number>;
  top_dashboards: Array<{
    dashboard_id: string;
    name: string;
    view_count: number;
  }>;
  top_charts: Array<{
    chart_id: string;
    name: string;
    view_count: number;
  }>;
  period_start: string;
  period_end: string;
}

// ============================================================================
// Global Filter Types
// ============================================================================

export interface GlobalFilterValue {
  filter_id: string;
  value: unknown;
}

// ============================================================================
// Health Types
// ============================================================================

export interface AnalyticsHealth {
  status: "healthy" | "unhealthy";
  database: "connected" | "disconnected";
  cache: {
    available: boolean;
    memory_used: string | null;
  };
}
