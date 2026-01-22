/**
 * API client for Gists module
 */

import { getAuthToken } from "./api";
import type {
  Gist,
  GistCreate,
  GistUpdate,
  GistListFilters,
  GistListResponse,
  GistVersion,
  TagSuggestion,
} from "@/types/gists";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export interface ApiResponse<T> {
  data?: T;
  error?: string;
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
 * Generic fetch wrapper for Gists API
 */
async function fetchGistsApi<T>(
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
// Gist CRUD
// ============================================================================

/**
 * List gists with filters
 */
export async function listGists(
  filters?: Partial<GistListFilters>
): Promise<ApiResponse<GistListResponse>> {
  const searchParams = new URLSearchParams();

  if (filters?.scope) {
    searchParams.set("scope", filters.scope);
  }
  if (filters?.tags && filters.tags.length > 0) {
    searchParams.set("tags", filters.tags.join(","));
  }
  if (filters?.language) {
    searchParams.set("language", filters.language);
  }
  if (filters?.search) {
    searchParams.set("search", filters.search);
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
  return fetchGistsApi<GistListResponse>(`/gists${query ? `?${query}` : ""}`);
}

/**
 * List SQL gists (saved queries).
 * Convenience wrapper around listGists with language preset to "sql".
 */
export async function listSqlGists(
  filters?: Omit<Partial<GistListFilters>, "language">
): Promise<ApiResponse<GistListResponse>> {
  return listGists({ ...filters, language: "sql" });
}

/**
 * Create a new gist
 */
export async function createGist(gist: GistCreate): Promise<ApiResponse<Gist>> {
  return fetchGistsApi<Gist>("/gists", {
    method: "POST",
    body: JSON.stringify(gist),
  });
}

/**
 * Get a gist by ID
 */
export async function getGist(gistId: string): Promise<ApiResponse<Gist>> {
  return fetchGistsApi<Gist>(`/gists/${gistId}`);
}

/**
 * Update a gist
 */
export async function updateGist(
  gistId: string,
  update: GistUpdate
): Promise<ApiResponse<Gist>> {
  return fetchGistsApi<Gist>(`/gists/${gistId}`, {
    method: "PUT",
    body: JSON.stringify(update),
  });
}

/**
 * Delete a gist
 */
export async function deleteGist(
  gistId: string
): Promise<ApiResponse<{ success: boolean; message: string }>> {
  return fetchGistsApi<{ success: boolean; message: string }>(
    `/gists/${gistId}`,
    { method: "DELETE" }
  );
}

// ============================================================================
// Star Operations
// ============================================================================

/**
 * Star a gist
 */
export async function starGist(
  gistId: string
): Promise<ApiResponse<{ success: boolean; message: string }>> {
  return fetchGistsApi<{ success: boolean; message: string }>(
    `/gists/${gistId}/star`,
    { method: "POST" }
  );
}

/**
 * Unstar a gist
 */
export async function unstarGist(
  gistId: string
): Promise<ApiResponse<{ success: boolean; message: string }>> {
  return fetchGistsApi<{ success: boolean; message: string }>(
    `/gists/${gistId}/star`,
    { method: "DELETE" }
  );
}

// ============================================================================
// Version History
// ============================================================================

/**
 * Get version history for a gist
 */
export async function getGistVersions(
  gistId: string,
  limit?: number
): Promise<ApiResponse<GistVersion[]>> {
  const params = limit ? `?limit=${limit}` : "";
  return fetchGistsApi<GistVersion[]>(`/gists/${gistId}/versions${params}`);
}

/**
 * Restore a gist to a specific version
 */
export async function restoreGistVersion(
  gistId: string,
  version: number,
  reason?: string
): Promise<ApiResponse<Gist>> {
  const params = reason
    ? `?reason=${encodeURIComponent(reason)}`
    : "";
  return fetchGistsApi<Gist>(
    `/gists/${gistId}/versions/${version}/restore${params}`,
    { method: "POST" }
  );
}

// ============================================================================
// Tags
// ============================================================================

/**
 * Get tag suggestions based on prefix
 */
export async function getTagSuggestions(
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
  return fetchGistsApi<TagSuggestion[]>(
    `/gists/tags/suggestions${query ? `?${query}` : ""}`
  );
}

/**
 * Get popular tags
 */
export async function getPopularTags(
  limit?: number
): Promise<ApiResponse<TagSuggestion[]>> {
  const params = limit ? `?limit=${limit}` : "";
  return fetchGistsApi<TagSuggestion[]>(`/gists/tags/popular${params}`);
}

// ============================================================================
// Health Check
// ============================================================================

/**
 * Check Gists module health
 */
export async function getGistsHealth(): Promise<
  ApiResponse<{ status: string; database: string; feature_enabled: boolean }>
> {
  return fetchGistsApi<{
    status: string;
    database: string;
    feature_enabled: boolean;
  }>("/gists/health");
}
