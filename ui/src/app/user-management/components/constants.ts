import type { AccessLevel, ModuleInfo } from "@/types/auth";

// Columns of the permission matrix, lowest to highest. `admin` adds the
// module's manage-tier actions (ADR 0001); it is not super admin.
export const ACCESS_LEVELS: AccessLevel[] = ["none", "reader", "contributor", "admin"];

// Fallback module list, used only while GET /modules is loading or
// unavailable. The backend module registry is the source of truth.
export const FALLBACK_MODULES: ModuleInfo[] = [
  { key: "catalog", display_name: "Neutron", description: null, actions: ["read", "write", "manage"], is_protected: true },
  { key: "ingestion", display_name: "Ingestion", description: null, actions: ["read", "write", "manage"], is_protected: true },
  { key: "query", display_name: "Query", description: null, actions: ["read", "write", "manage"], is_protected: true },
  { key: "logs", display_name: "Logs", description: null, actions: ["read", "write", "manage"], is_protected: true },
  { key: "scheduler", display_name: "Scheduler", description: null, actions: ["read", "write", "manage"], is_protected: true },
  { key: "configurations", display_name: "Configurations", description: null, actions: ["read", "write", "manage"], is_protected: true },
  { key: "user_management", display_name: "User Management", description: null, actions: ["read", "write", "manage"], is_protected: true },
  { key: "shield", display_name: "Data Policies", description: null, actions: ["read", "write", "manage"], is_protected: true },
  { key: "workspaces", display_name: "Workspaces", description: null, actions: ["read", "write", "manage"], is_protected: true },
  { key: "compute", display_name: "Compute", description: null, actions: ["read", "write", "manage"], is_protected: true },
];

// Legacy exports, kept for callers that want a flat key list.
export const MODULES: string[] = FALLBACK_MODULES.map((m) => m.key);
export const MODULE_DISPLAY_NAMES: Record<string, string> = Object.fromEntries(
  FALLBACK_MODULES.map((m) => [m.key, m.display_name]),
);
