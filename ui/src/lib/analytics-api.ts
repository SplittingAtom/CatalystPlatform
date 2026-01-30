/**
 * API client for Analytics module
 */

import { getSessionId } from "./bi-session";
import { getAuthToken } from "./api";
import type {
  CacheStats,
  CacheInvalidateRequest,
  CacheInvalidateResponse,
  ShareLink,
  ShareLinkCreate,
  ShareLinkVerifyRequest,
  ShareLinkVerifyResponse,
  SharedContent,
  DashboardPermissionsResponse,
  DashboardPermissionUpdate,
  ExportRequest,
  ExportFormat,
  UsageStats,
  AnalyticsHealth,
} from "@/types/analytics";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export interface ApiResponse<T> {
  data?: T;
  error?: string;
}

/**
 * Get headers for API requests including session ID and auth token
 */
function getHeaders(): HeadersInit {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    "X-Session-ID": getSessionId(),
  };

  const authToken = getAuthToken();
  if (authToken) {
    headers["Authorization"] = `Bearer ${authToken}`;
  }

  return headers;
}

/**
 * Generic fetch wrapper for Analytics API
 */
async function fetchAnalyticsApi<T>(
  endpoint: string,
  options?: RequestInit
): Promise<ApiResponse<T>> {
  try {
    const response = await fetch(`${API_BASE}${endpoint}`, {
      ...options,
      headers: {
        ...getHeaders(),
        ...options?.headers,
      },
    });

    if (!response.ok) {
      const error = await response.text();
      return { error: error || `HTTP ${response.status}` };
    }

    const data = await response.json();
    return { data };
  } catch (error) {
    return { error: String(error) };
  }
}

// ============================================================================
// Cache API
// ============================================================================

/**
 * Get cache statistics
 */
export async function getCacheStats(): Promise<ApiResponse<CacheStats>> {
  return fetchAnalyticsApi<CacheStats>("/analytics/cache/stats");
}

/**
 * Invalidate cache entries
 */
export async function invalidateCache(
  request: CacheInvalidateRequest
): Promise<ApiResponse<CacheInvalidateResponse>> {
  return fetchAnalyticsApi<CacheInvalidateResponse>(
    "/analytics/cache/invalidate",
    {
      method: "POST",
      body: JSON.stringify(request),
    }
  );
}

/**
 * Clear all cache entries
 */
export async function clearCache(): Promise<
  ApiResponse<{ success: boolean; cleared_count: number; message: string }>
> {
  return fetchAnalyticsApi<{
    success: boolean;
    cleared_count: number;
    message: string;
  }>("/analytics/cache/clear", { method: "DELETE" });
}

// ============================================================================
// Share Link API
// ============================================================================

/**
 * Create a share link for a dashboard or chart
 */
export async function createShareLink(
  request: ShareLinkCreate
): Promise<ApiResponse<ShareLink>> {
  return fetchAnalyticsApi<ShareLink>("/analytics/share", {
    method: "POST",
    body: JSON.stringify(request),
  });
}

/**
 * Get shared content by token (public endpoint)
 */
export async function getSharedContent(
  token: string
): Promise<ApiResponse<SharedContent>> {
  return fetchAnalyticsApi<SharedContent>(`/analytics/share/${token}`);
}

/**
 * Verify password for protected share link
 */
export async function verifySharePassword(
  token: string,
  password: string
): Promise<ApiResponse<ShareLinkVerifyResponse>> {
  return fetchAnalyticsApi<ShareLinkVerifyResponse>(
    `/analytics/share/${token}/verify`,
    {
      method: "POST",
      body: JSON.stringify({ password } as ShareLinkVerifyRequest),
    }
  );
}

/**
 * Delete a share link
 */
export async function deleteShareLink(
  linkId: string
): Promise<ApiResponse<{ success: boolean; message: string }>> {
  return fetchAnalyticsApi<{ success: boolean; message: string }>(
    `/analytics/share/${linkId}`,
    { method: "DELETE" }
  );
}

/**
 * List share links for a dashboard
 */
export async function listDashboardShareLinks(
  dashboardId: string
): Promise<ApiResponse<ShareLink[]>> {
  return fetchAnalyticsApi<ShareLink[]>(
    `/analytics/share/dashboard/${dashboardId}/links`
  );
}

// ============================================================================
// Export API
// ============================================================================

/**
 * Export dashboard or chart to CSV
 * Returns a blob URL for download
 */
export async function exportToCsv(
  request: ExportRequest
): Promise<{ url?: string; filename?: string; error?: string }> {
  try {
    const response = await fetch(`${API_BASE}/analytics/export/csv`, {
      method: "POST",
      headers: getHeaders(),
      body: JSON.stringify({ ...request, format: "csv" }),
    });

    if (!response.ok) {
      const error = await response.text();
      return { error: error || `HTTP ${response.status}` };
    }

    // Get filename from Content-Disposition header
    const contentDisposition = response.headers.get("Content-Disposition");
    let filename = "export.csv";
    if (contentDisposition) {
      const match = contentDisposition.match(/filename="(.+)"/);
      if (match) {
        filename = match[1];
      }
    }

    const blob = await response.blob();
    const url = URL.createObjectURL(blob);

    return { url, filename };
  } catch (error) {
    return { error: String(error) };
  }
}

/**
 * Export dashboard or chart to Excel
 * Returns a blob URL for download
 */
export async function exportToExcel(
  request: ExportRequest
): Promise<{ url?: string; filename?: string; error?: string }> {
  try {
    const response = await fetch(`${API_BASE}/analytics/export/excel`, {
      method: "POST",
      headers: getHeaders(),
      body: JSON.stringify({ ...request, format: "excel" }),
    });

    if (!response.ok) {
      const error = await response.text();
      return { error: error || `HTTP ${response.status}` };
    }

    // Get filename from Content-Disposition header
    const contentDisposition = response.headers.get("Content-Disposition");
    let filename = "export.xlsx";
    if (contentDisposition) {
      const match = contentDisposition.match(/filename="(.+)"/);
      if (match) {
        filename = match[1];
      }
    }

    const blob = await response.blob();
    const url = URL.createObjectURL(blob);

    return { url, filename };
  } catch (error) {
    return { error: String(error) };
  }
}

/**
 * Trigger download from blob URL
 */
export function downloadFile(url: string, filename: string): void {
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);

  // Clean up blob URL after download starts
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

// ============================================================================
// Permissions API
// ============================================================================

/**
 * Get dashboard permissions
 */
export async function getDashboardPermissions(
  dashboardId: string
): Promise<ApiResponse<DashboardPermissionsResponse>> {
  return fetchAnalyticsApi<DashboardPermissionsResponse>(
    `/analytics/dashboards/${dashboardId}/permissions`
  );
}

/**
 * Update dashboard permissions
 */
export async function updateDashboardPermissions(
  dashboardId: string,
  update: DashboardPermissionUpdate
): Promise<ApiResponse<DashboardPermissionsResponse>> {
  return fetchAnalyticsApi<DashboardPermissionsResponse>(
    `/analytics/dashboards/${dashboardId}/permissions`,
    {
      method: "PUT",
      body: JSON.stringify(update),
    }
  );
}

// ============================================================================
// Usage Statistics API
// ============================================================================

/**
 * Get usage statistics
 */
export async function getUsageStats(
  days: number = 7
): Promise<ApiResponse<UsageStats>> {
  return fetchAnalyticsApi<UsageStats>(`/analytics/usage/stats?days=${days}`);
}

// ============================================================================
// Health Check
// ============================================================================

/**
 * Check analytics module health
 */
export async function getAnalyticsHealth(): Promise<
  ApiResponse<AnalyticsHealth>
> {
  return fetchAnalyticsApi<AnalyticsHealth>("/analytics/health");
}
