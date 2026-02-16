/**
 * API client for Data Policies (Shield) module.
 */

import { fetchApi } from "./client";
import type { ApiResponse } from "./client";
import type {
  DataPolicy,
  PolicyCreate,
  PolicyUpdate,
  PolicyListResponse,
  AuditLogResponse,
} from "@/types/data-policies";

// ============================================================================
// Policy CRUD
// ============================================================================

export async function listPolicies(): Promise<ApiResponse<PolicyListResponse>> {
  return fetchApi<PolicyListResponse>("/data-policies");
}

export async function getPolicy(
  id: string
): Promise<ApiResponse<DataPolicy>> {
  return fetchApi<DataPolicy>(`/data-policies/${id}`);
}

export async function createPolicy(
  policy: PolicyCreate
): Promise<ApiResponse<DataPolicy>> {
  return fetchApi<DataPolicy>("/data-policies", {
    method: "POST",
    body: JSON.stringify(policy),
  });
}

export async function updatePolicy(
  id: string,
  update: PolicyUpdate
): Promise<ApiResponse<DataPolicy>> {
  return fetchApi<DataPolicy>(`/data-policies/${id}`, {
    method: "PUT",
    body: JSON.stringify(update),
  });
}

export async function deletePolicy(
  id: string
): Promise<ApiResponse<void>> {
  return fetchApi<void>(`/data-policies/${id}`, {
    method: "DELETE",
  });
}

// ============================================================================
// Audit Log
// ============================================================================

export async function getAuditLog(params?: {
  user_id?: string;
  table?: string;
  limit?: number;
  offset?: number;
}): Promise<ApiResponse<AuditLogResponse>> {
  const searchParams = new URLSearchParams();
  if (params?.user_id) searchParams.set("user_id", params.user_id);
  if (params?.table) searchParams.set("table", params.table);
  if (params?.limit) searchParams.set("limit", String(params.limit));
  if (params?.offset) searchParams.set("offset", String(params.offset));

  const qs = searchParams.toString();
  return fetchApi<AuditLogResponse>(
    `/data-policies/audit${qs ? `?${qs}` : ""}`
  );
}

// ============================================================================
// Cache Management
// ============================================================================

export async function invalidateCache(): Promise<ApiResponse<void>> {
  return fetchApi<void>("/data-policies/cache/invalidate", {
    method: "POST",
  });
}
