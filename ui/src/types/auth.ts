/**
 * Authentication and RBAC types for Catalyst AI Datalake
 */

// Module types that can be protected
export type Module =
  | "catalog"
  | "ingestion"
  | "wrangling"
  | "query"
  | "bi"
  | "logs"
  | "scheduler"
  | "configurations"
  | "user_management"
  | "shield"
  | "workspaces"
  | "compute";

// Access levels for permissions
export type AccessLevel = "none" | "reader" | "contributor";

// Permission for a single module
export interface Permission {
  module: Module;
  access: AccessLevel;
}

// Complete permission matrix for all modules
export interface PermissionMatrix {
  catalog: AccessLevel;
  ingestion: AccessLevel;
  wrangling: AccessLevel;
  query: AccessLevel;
  bi: AccessLevel;
  logs: AccessLevel;
  scheduler: AccessLevel;
  configurations: AccessLevel;
  user_management: AccessLevel;
  shield: AccessLevel;
  workspaces: AccessLevel;
  compute: AccessLevel;
}

// Role with permissions
export interface Role {
  id: string;
  name: string;
  description: string | null;
  is_default: boolean;
  permissions: Permission[];
  created_at: string;
  updated_at: string;
}

// Group summary for user details
export interface GroupSummary {
  id: string;
  name: string;
  description: string | null;
  role_id: string | null;
  role_name: string | null;
  member_count: number;
  created_at: string;
}

// User summary for listings
export interface UserSummary {
  id: string;
  email: string;
  display_name: string | null;
  is_active: boolean;
  is_super_admin: boolean;
  role_name: string | null;
  group_names: string[];
  created_at: string;
}

// Full user details
export interface User {
  id: string;
  supabase_id: string | null;
  email: string;
  display_name: string | null;
  role_id: string | null;
  role: Role | null;
  is_active: boolean;
  is_super_admin: boolean;
  last_login_at: string | null;
  groups: GroupSummary[];
  effective_permissions: PermissionMatrix;
  created_at: string;
  updated_at: string;
}

// Current authenticated user
export interface CurrentUser {
  id: string;
  supabase_id: string | null;
  email: string;
  display_name: string | null;
  role: Role | null;
  groups: GroupSummary[];
  is_super_admin: boolean;
  effective_permissions: PermissionMatrix;
  is_service_account: boolean;
}

// Auth status response
export interface AuthStatus {
  enabled: boolean;
  supabase_url?: string;
}

// Auth context type for React provider
export interface AuthContextType {
  user: CurrentUser | null;
  isLoading: boolean;
  authEnabled: boolean;
  supabaseUrl: string | null;
  permissions: PermissionMatrix | null;
  login: (email: string, password: string) => Promise<{ error?: string }>;
  logout: () => Promise<void>;
  hasAccess: (module: Module, level?: AccessLevel) => boolean;
  canRead: (module: Module) => boolean;
  canWrite: (module: Module) => boolean;
}

// Group with members and role assignment
export interface Group {
  id: string;
  name: string;
  description: string | null;
  role_id: string | null;
  role: Role | null;
  permissions: Permission[];  // Override permissions
  members: UserSummary[];
  is_idp_managed: boolean;
  idp_source: string | null;
  created_at: string;
  updated_at: string;
}

// Service account
export interface ServiceAccount {
  id: string;
  name: string;
  description: string | null;
  key_prefix: string;
  role_id: string | null;
  permissions: Permission[];
  is_active: boolean;
  last_used_at: string | null;
  expires_at: string | null;
  created_by: string | null;
  created_at: string;
  updated_at: string;
}

// Service account with API key (only on creation)
export interface ServiceAccountWithKey extends ServiceAccount {
  api_key: string;
}

// Request types
export interface UserCreate {
  email: string;
  display_name?: string;
  role_id?: string;
  is_super_admin?: boolean;
  group_ids?: string[];
}

export interface UserUpdate {
  email?: string;
  display_name?: string;
  role_id?: string;
  is_active?: boolean;
  is_super_admin?: boolean;
  group_ids?: string[];
}

export interface RoleCreate {
  name: string;
  description?: string;
  is_default?: boolean;
  permissions?: Permission[];
}

export interface RoleUpdate {
  name?: string;
  description?: string;
  is_default?: boolean;
  permissions?: Permission[];
}

export interface GroupCreate {
  name: string;
  description?: string;
  role_id?: string | null;  // Assign a role to this group
  permissions?: Permission[];  // Override permissions
  user_ids?: string[];
}

export interface GroupUpdate {
  name?: string;
  description?: string;
  role_id?: string | null;  // Can be explicitly set to null to remove
  permissions?: Permission[];
  user_ids?: string[];
}

export interface ServiceAccountCreate {
  name: string;
  description?: string;
  role_id?: string;
  permissions?: Permission[];
  expires_at?: string;
}

// List response types
export interface UserListResponse {
  users: UserSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface RoleListResponse {
  roles: Role[];
  total: number;
}

export interface GroupListResponse {
  groups: GroupSummary[];
  total: number;
}

export interface ServiceAccountListResponse {
  accounts: ServiceAccount[];
  total: number;
}

// Helper functions
export function hasAccess(
  permissions: PermissionMatrix | null,
  module: Module,
  required: AccessLevel = "reader"
): boolean {
  if (!permissions) return false;

  const accessOrder: Record<AccessLevel, number> = {
    none: 0,
    reader: 1,
    contributor: 2,
  };

  const userAccess = permissions[module];
  return accessOrder[userAccess] >= accessOrder[required];
}

export function canRead(permissions: PermissionMatrix | null, module: Module): boolean {
  return hasAccess(permissions, module, "reader");
}

export function canWrite(permissions: PermissionMatrix | null, module: Module): boolean {
  return hasAccess(permissions, module, "contributor");
}

// Default anonymous permissions (full access when auth is disabled)
export const ANONYMOUS_PERMISSIONS: PermissionMatrix = {
  catalog: "contributor",
  ingestion: "contributor",
  wrangling: "contributor",
  query: "contributor",
  bi: "contributor",
  logs: "contributor",
  scheduler: "contributor",
  configurations: "contributor",
  user_management: "contributor",
  shield: "contributor",
  workspaces: "contributor",
  compute: "contributor",
};

// Default anonymous user
export const ANONYMOUS_USER: CurrentUser = {
  id: "00000000-0000-0000-0000-000000000000",
  supabase_id: null,
  email: "anonymous@catalyst.local",
  display_name: "Anonymous",
  role: null,
  groups: [],
  is_super_admin: true,
  effective_permissions: ANONYMOUS_PERMISSIONS,
  is_service_account: false,
};
