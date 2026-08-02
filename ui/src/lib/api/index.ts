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
export * from "./gists";
export * from "./scheduler";
export * from "./reactor";
export {
  listPolicies,
  getPolicy,
  createPolicy,
  updatePolicy,
  deletePolicy,
  getAuditLog as getPolicyAuditLog,
  invalidateCache as invalidatePoliciesCache,
} from "./data-policies";
export * from "./databases";
export * from "./infrastructure";
export * from "./endpoint-security";
export * from "./event-hub";
export * from "./features";
export * from "./catalog-backup";
export * from "./terminal-config";
export * from "./query-history";
