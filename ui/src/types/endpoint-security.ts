/**
 * TypeScript types for endpoint security configuration.
 */

export type AuthMode = "no_auth" | "key_auth";

export interface EndpointPolicy {
  id: number;
  module: string;
  auth_mode: AuthMode;
  description: string | null;
  created_at: string;
  updated_at: string;
  updated_by: string;
}

export interface EndpointPolicySummary {
  module: string;
  auth_mode: AuthMode;
  description: string | null;
  updated_at: string;
  updated_by: string;
  is_protected: boolean;
}

export interface EndpointPolicyUpdate {
  auth_mode: AuthMode;
  reason?: string;
}

export interface EndpointPolicyAudit {
  id: number;
  module: string;
  old_auth_mode: AuthMode | null;
  new_auth_mode: AuthMode;
  changed_by: string;
  changed_at: string;
  ip_address: string | null;
  reason: string | null;
}

export interface EndpointPolicyListResponse {
  policies: EndpointPolicySummary[];
  total: number;
}

export interface EndpointPolicyAuditListResponse {
  items: EndpointPolicyAudit[];
  total: number;
  limit: number;
  offset: number;
}

export interface BulkUpdateResponse {
  success: boolean;
  updated_count: number;
  skipped_modules: string[];
  message: string;
}

/**
 * Module metadata for UI display.
 */
export interface ModuleMetadata {
  label: string;
  description: string;
  icon: string;
  isProtected: boolean;
}

/**
 * Metadata for all modules.
 */
export const MODULE_METADATA: Record<string, ModuleMetadata> = {
  catalog: {
    label: "Neutron",
    description: "Browse and manage your Iceberg catalog, tables, and schemas",
    icon: "Database",
    isProtected: false,
  },
  ingestion: {
    label: "Ingestion",
    description: "Upload files and ingest data from APIs",
    icon: "Upload",
    isProtected: false,
  },
  wrangling: {
    label: "Wrangling",
    description: "Transform and clean data with visual pipelines",
    icon: "Workflow",
    isProtected: false,
  },
  query: {
    label: "Query",
    description: "Execute SQL queries against the data lake",
    icon: "Search",
    isProtected: false,
  },
  bi: {
    label: "Insights",
    description: "Create dashboards and visualizations",
    icon: "BarChart3",
    isProtected: false,
  },
  logs: {
    label: "Logs",
    description: "View application and system logs",
    icon: "FileText",
    isProtected: false,
  },
  scheduler: {
    label: "Scheduler",
    description: "Schedule and manage data jobs",
    icon: "Clock",
    isProtected: false,
  },
  functions: {
    label: "Functions",
    description: "Execute Python functions on data",
    icon: "Code",
    isProtected: false,
  },
  gists: {
    label: "Gists",
    description: "Share code snippets and queries",
    icon: "FileCode",
    isProtected: false,
  },
  configurations: {
    label: "Configurations",
    description: "System settings and feature flags",
    icon: "Settings",
    isProtected: true,
  },
  user_management: {
    label: "User Management",
    description: "Users, roles, and permissions",
    icon: "Users",
    isProtected: true,
  },
};

/**
 * Get display label for auth mode.
 */
export function getAuthModeLabel(mode: AuthMode): string {
  return mode === "no_auth" ? "No Authentication" : "Key-based Authentication";
}

/**
 * Get color class for auth mode badge.
 */
export function getAuthModeColor(mode: AuthMode): string {
  return mode === "no_auth" ? "bg-amber-500/10 text-amber-500" : "bg-green-500/10 text-green-500";
}
