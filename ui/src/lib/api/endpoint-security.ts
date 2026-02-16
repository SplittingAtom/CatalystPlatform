/**
 * API client for endpoint security management.
 */

import { getAuthToken } from "./client";
import type {
  AuthMode,
  EndpointPolicy,
  EndpointPolicyAuditListResponse,
  EndpointPolicyListResponse,
  EndpointPolicySummary,
  BulkUpdateResponse,
} from "@/types/endpoint-security";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

/**
 * Get authorization headers.
 */
function getAuthHeaders(): HeadersInit {
  const token = getAuthToken();
  const headers: HeadersInit = {
    "Content-Type": "application/json",
  };
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  return headers;
}

/**
 * Get all endpoint security policies.
 */
export async function getEndpointPolicies(): Promise<EndpointPolicyListResponse> {
  const response = await fetch(`${API_BASE}/endpoint-security/policies`, {
    headers: getAuthHeaders(),
  });

  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: "Failed to fetch policies" }));
    throw new Error(error.detail || "Failed to fetch endpoint policies");
  }

  return response.json();
}

/**
 * Get a single endpoint security policy.
 */
export async function getEndpointPolicy(module: string): Promise<EndpointPolicy> {
  const response = await fetch(`${API_BASE}/endpoint-security/policies/${module}`, {
    headers: getAuthHeaders(),
  });

  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: "Failed to fetch policy" }));
    throw new Error(error.detail || "Failed to fetch endpoint policy");
  }

  return response.json();
}

/**
 * Update an endpoint security policy.
 */
export async function updateEndpointPolicy(
  module: string,
  authMode: AuthMode,
  reason?: string
): Promise<EndpointPolicy> {
  const response = await fetch(`${API_BASE}/endpoint-security/policies/${module}`, {
    method: "PUT",
    headers: getAuthHeaders(),
    body: JSON.stringify({
      auth_mode: authMode,
      reason: reason || undefined,
    }),
  });

  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: "Failed to update policy" }));
    throw new Error(error.detail || "Failed to update endpoint policy");
  }

  return response.json();
}

/**
 * Bulk update multiple endpoint security policies.
 */
export async function bulkUpdatePolicies(
  updates: Array<{ module: string; auth_mode: AuthMode }>,
  reason?: string
): Promise<BulkUpdateResponse> {
  const response = await fetch(`${API_BASE}/endpoint-security/bulk-update`, {
    method: "POST",
    headers: getAuthHeaders(),
    body: JSON.stringify({
      updates: updates.map((u) => [u.module, u.auth_mode]),
      reason: reason || undefined,
    }),
  });

  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: "Failed to bulk update" }));
    throw new Error(error.detail || "Failed to bulk update policies");
  }

  return response.json();
}

/**
 * Get endpoint security audit log.
 */
export async function getEndpointPolicyAudit(
  module?: string,
  limit: number = 50,
  offset: number = 0
): Promise<EndpointPolicyAuditListResponse> {
  const params = new URLSearchParams();
  if (module) params.set("module", module);
  params.set("limit", limit.toString());
  params.set("offset", offset.toString());

  const response = await fetch(`${API_BASE}/endpoint-security/audit?${params}`, {
    headers: getAuthHeaders(),
  });

  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: "Failed to fetch audit log" }));
    throw new Error(error.detail || "Failed to fetch audit log");
  }

  return response.json();
}

/**
 * Get protected modules list.
 */
export async function getProtectedModules(): Promise<{ protected_modules: string[]; description: string }> {
  const response = await fetch(`${API_BASE}/endpoint-security/protected-modules`, {
    headers: getAuthHeaders(),
  });

  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: "Failed to fetch protected modules" }));
    throw new Error(error.detail || "Failed to fetch protected modules");
  }

  return response.json();
}
