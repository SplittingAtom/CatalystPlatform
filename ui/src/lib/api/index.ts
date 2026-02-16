/**
 * API Client Barrel Export
 *
 * Re-exports all API modules from a single entry point.
 * Import from "@/lib/api" or "@/lib/api/{module}" for tree-shaking.
 */

// Shared infrastructure
export { setAuthToken, getAuthToken, fetchApi, fetchRustApi, deduplicatedFetch, API_BASE, RUST_API_BASE } from "./client";
export type { ApiResponse } from "./client";

// Module APIs
export * from "./views";
export * from "./bi";
export * from "./gists";
export * from "./functions";
export * from "./scheduler";
export * from "./reactor";
// analytics and data-policies both export `invalidateCache`.
// Use namespaced re-exports to avoid collision.
export {
  getCacheStats,
  invalidateCache as invalidateAnalyticsCache,
  clearCache,
  createShareLink,
  getSharedContent,
  verifySharePassword,
  deleteShareLink,
  listDashboardShareLinks,
  exportToCsv,
  exportToExcel,
  downloadFile,
  getDashboardPermissions,
  updateDashboardPermissions,
  getUsageStats,
  getAnalyticsHealth,
} from "./analytics";
export {
  listPolicies,
  getPolicy,
  createPolicy,
  updatePolicy,
  deletePolicy,
  getAuditLog as getPolicyAuditLog,
  invalidateCache as invalidatePoliciesCache,
} from "./data-policies";
export * from "./collections";
export * from "./databases";
export * from "./domain-modeling";
export * from "./infrastructure";
export * from "./endpoint-security";
export * from "./event-hub";
export * from "./catalog-backup";
export * from "./terminal-config";
export * from "./query-history";
