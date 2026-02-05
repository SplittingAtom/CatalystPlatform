/**
 * API client for Views module
 *
 * Apache Iceberg Views provide a way to save and share SQL queries as named,
 * reusable objects within the catalog hierarchy.
 */

import { getAuthToken } from "./api";
import type {
  View,
  ViewCreate,
  ViewUpdate,
  ViewListFilters,
  ViewListResponse,
  ViewSummary,
  ViewVersionHistory,
  ViewField,
  ViewDataResponse,
  TagSuggestion,
  ViewsHealthResponse,
} from "@/types/views";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export interface ApiResponse<T> {
  data?: T;
  error?: string;
}

// ============================================================================
// Request Deduplication
// ============================================================================

// Cache for in-flight requests to deduplicate concurrent calls
const pendingRequests = new Map<string, Promise<ApiResponse<unknown>>>();

/**
 * Deduplicate concurrent requests with the same cache key.
 * Multiple calls with the same key will share the same in-flight promise.
 */
function deduplicatedFetch<T>(
  cacheKey: string,
  fetchFn: () => Promise<ApiResponse<T>>
): Promise<ApiResponse<T>> {
  const existing = pendingRequests.get(cacheKey);
  if (existing) {
    return existing as Promise<ApiResponse<T>>;
  }

  const promise = fetchFn().finally(() => {
    pendingRequests.delete(cacheKey);
  });

  pendingRequests.set(cacheKey, promise as Promise<ApiResponse<unknown>>);
  return promise;
}

/**
 * Get headers for API requests including auth token
 */
function getHeaders(): HeadersInit {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };

  const authToken = getAuthToken();
  if (authToken) {
    headers["Authorization"] = `Bearer ${authToken}`;
  }

  return headers;
}

/**
 * Generic fetch wrapper for Views API
 */
async function fetchViewsApi<T>(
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
      try {
        const parsed = JSON.parse(error);
        return { error: parsed.detail || `HTTP ${response.status}` };
      } catch {
        return { error: error || `HTTP ${response.status}` };
      }
    }

    const data = await response.json();
    return { data };
  } catch (error) {
    return { error: String(error) };
  }
}

// ============================================================================
// View CRUD
// ============================================================================

/**
 * List views with filters
 */
export async function listViews(
  filters?: Partial<ViewListFilters>
): Promise<ApiResponse<ViewListResponse>> {
  const searchParams = new URLSearchParams();

  if (filters?.scope) {
    searchParams.set("scope", filters.scope);
  }
  if (filters?.catalog) {
    searchParams.set("catalog", filters.catalog);
  }
  if (filters?.namespace) {
    searchParams.set("namespace", filters.namespace);
  }
  if (filters?.visibility) {
    searchParams.set("visibility", filters.visibility);
  }
  if (filters?.tags && filters.tags.length > 0) {
    searchParams.set("tags", filters.tags.join(","));
  }
  if (filters?.search) {
    searchParams.set("search", filters.search);
  }
  if (filters?.starred_only) {
    searchParams.set("starred_only", "true");
  }
  if (filters?.page) {
    searchParams.set("page", String(filters.page));
  }
  if (filters?.limit) {
    searchParams.set("limit", String(filters.limit));
  }
  if (filters?.sort_by) {
    searchParams.set("sort_by", filters.sort_by);
  }
  if (filters?.sort_order) {
    searchParams.set("sort_order", filters.sort_order);
  }

  const query = searchParams.toString();
  const endpoint = `/views${query ? `?${query}` : ""}`;

  // Deduplicate concurrent requests with same filters
  return deduplicatedFetch<ViewListResponse>(
    `listViews:${query}`,
    () => fetchViewsApi<ViewListResponse>(endpoint)
  );
}

/**
 * List views in a specific namespace
 */
export async function listViewsInNamespace(
  catalog: string,
  namespace: string
): Promise<ApiResponse<ViewSummary[]>> {
  return fetchViewsApi<ViewSummary[]>(`/views/catalog/${catalog}/${namespace}`);
}

/**
 * Create a new view
 */
export async function createView(view: ViewCreate): Promise<ApiResponse<View>> {
  return fetchViewsApi<View>("/views", {
    method: "POST",
    body: JSON.stringify(view),
  });
}

/**
 * Get a view by ID
 */
export async function getView(viewId: string): Promise<ApiResponse<View>> {
  return fetchViewsApi<View>(`/views/${viewId}`);
}

/**
 * Update a view (creates new version if SQL changed)
 */
export async function updateView(
  viewId: string,
  update: ViewUpdate
): Promise<ApiResponse<View>> {
  return fetchViewsApi<View>(`/views/${viewId}`, {
    method: "PUT",
    body: JSON.stringify(update),
  });
}

/**
 * Delete a view
 */
export async function deleteView(
  viewId: string
): Promise<ApiResponse<{ success: boolean; message: string }>> {
  return fetchViewsApi<{ success: boolean; message: string }>(
    `/views/${viewId}`,
    { method: "DELETE" }
  );
}

// ============================================================================
// Version History
// ============================================================================

/**
 * Get version history for a view
 */
export async function getViewVersions(
  viewId: string,
  limit?: number
): Promise<ApiResponse<ViewVersionHistory>> {
  const params = limit ? `?limit=${limit}` : "";
  return fetchViewsApi<ViewVersionHistory>(`/views/${viewId}/versions${params}`);
}

/**
 * Restore a view to a specific version (creates new version)
 */
export async function restoreViewVersion(
  viewId: string,
  versionId: number,
  reason?: string
): Promise<ApiResponse<View>> {
  const params = reason ? `?reason=${encodeURIComponent(reason)}` : "";
  return fetchViewsApi<View>(`/views/${viewId}/restore/${versionId}${params}`, {
    method: "POST",
  });
}

// ============================================================================
// Schema and Data
// ============================================================================

/**
 * Get the current schema of a view
 */
export async function getViewSchema(
  viewId: string
): Promise<ApiResponse<ViewField[]>> {
  return fetchViewsApi<ViewField[]>(`/views/${viewId}/schema`);
}

/**
 * Execute view and return data preview
 */
export async function executeView(
  viewId: string,
  limit?: number
): Promise<ApiResponse<ViewDataResponse>> {
  const params = limit ? `?limit=${limit}` : "";
  return fetchViewsApi<ViewDataResponse>(`/views/${viewId}/data${params}`);
}

// ============================================================================
// Star Operations
// ============================================================================

/**
 * Star a view
 */
export async function starView(
  viewId: string
): Promise<ApiResponse<{ success: boolean; message: string }>> {
  return fetchViewsApi<{ success: boolean; message: string }>(
    `/views/${viewId}/star`,
    { method: "POST" }
  );
}

/**
 * Unstar a view
 */
export async function unstarView(
  viewId: string
): Promise<ApiResponse<{ success: boolean; message: string }>> {
  return fetchViewsApi<{ success: boolean; message: string }>(
    `/views/${viewId}/star`,
    { method: "DELETE" }
  );
}

// ============================================================================
// Tags
// ============================================================================

/**
 * Get tag suggestions based on prefix
 */
export async function getViewTagSuggestions(
  prefix: string,
  limit?: number
): Promise<ApiResponse<TagSuggestion[]>> {
  const params = new URLSearchParams();
  if (prefix) {
    params.set("prefix", prefix);
  }
  if (limit) {
    params.set("limit", String(limit));
  }
  const query = params.toString();
  return fetchViewsApi<TagSuggestion[]>(
    `/views/tags/suggestions${query ? `?${query}` : ""}`
  );
}

/**
 * Get popular tags
 */
export async function getPopularViewTags(
  limit?: number
): Promise<ApiResponse<TagSuggestion[]>> {
  const params = limit ? `?limit=${limit}` : "";
  return fetchViewsApi<TagSuggestion[]>(`/views/tags/popular${params}`);
}

// ============================================================================
// Health Check
// ============================================================================

/**
 * Check Views module health
 */
export async function getViewsHealth(): Promise<ApiResponse<ViewsHealthResponse>> {
  return fetchViewsApi<ViewsHealthResponse>("/views/health");
}
