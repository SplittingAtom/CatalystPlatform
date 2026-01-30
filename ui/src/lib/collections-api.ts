/**
 * API client for Dashboard Collections module
 */

import { getSessionId } from "./bi-session";
import { getAuthToken } from "./api";
import type {
  Collection,
  CollectionCreate,
  CollectionUpdate,
  CollectionSummary,
  CollectionItem,
  CollectionItemAdd,
  CollectionTreeResponse,
  CollectionPermissionsResponse,
  CollectionPermissionUpdate,
  CollectionAncestorsResponse,
  MoveDashboardRequest,
  MoveCollectionRequest,
} from "@/types/collections";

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
 * Generic fetch wrapper for Collections API
 */
async function fetchCollectionsApi<T>(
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
// Collection CRUD
// ============================================================================

/**
 * Create a new collection
 */
export async function createCollection(
  collection: CollectionCreate
): Promise<ApiResponse<Collection>> {
  return fetchCollectionsApi<Collection>("/collections", {
    method: "POST",
    body: JSON.stringify(collection),
  });
}

/**
 * List collections at a specific level
 */
export async function listCollections(params?: {
  parent_id?: string;
  limit?: number;
  offset?: number;
}): Promise<ApiResponse<CollectionSummary[]>> {
  const searchParams = new URLSearchParams();
  if (params?.parent_id) searchParams.set("parent_id", params.parent_id);
  if (params?.limit) searchParams.set("limit", String(params.limit));
  if (params?.offset) searchParams.set("offset", String(params.offset));

  const query = searchParams.toString();
  return fetchCollectionsApi<CollectionSummary[]>(
    `/collections${query ? `?${query}` : ""}`
  );
}

/**
 * Get collection tree with dashboards
 */
export async function getCollectionTree(
  includeDashboards: boolean = true
): Promise<ApiResponse<CollectionTreeResponse>> {
  return fetchCollectionsApi<CollectionTreeResponse>(
    `/collections/tree?include_dashboards=${includeDashboards}`
  );
}

/**
 * Get a collection by ID
 */
export async function getCollection(
  collectionId: string
): Promise<ApiResponse<Collection>> {
  return fetchCollectionsApi<Collection>(`/collections/${collectionId}`);
}

/**
 * Update a collection
 */
export async function updateCollection(
  collectionId: string,
  update: CollectionUpdate
): Promise<ApiResponse<Collection>> {
  return fetchCollectionsApi<Collection>(`/collections/${collectionId}`, {
    method: "PUT",
    body: JSON.stringify(update),
  });
}

/**
 * Delete a collection
 */
export async function deleteCollection(
  collectionId: string
): Promise<ApiResponse<{ success: boolean; message: string }>> {
  return fetchCollectionsApi<{ success: boolean; message: string }>(
    `/collections/${collectionId}`,
    { method: "DELETE" }
  );
}

/**
 * Move a collection to a different parent
 */
export async function moveCollection(
  collectionId: string,
  request: MoveCollectionRequest
): Promise<ApiResponse<Collection>> {
  return fetchCollectionsApi<Collection>(`/collections/${collectionId}/move`, {
    method: "POST",
    body: JSON.stringify(request),
  });
}

/**
 * Get collection ancestors (for breadcrumb)
 */
export async function getCollectionAncestors(
  collectionId: string
): Promise<ApiResponse<CollectionAncestorsResponse>> {
  return fetchCollectionsApi<CollectionAncestorsResponse>(
    `/collections/${collectionId}/ancestors`
  );
}

// ============================================================================
// Collection Items (Dashboards)
// ============================================================================

/**
 * Get dashboards in a collection
 */
export async function getCollectionDashboards(collectionId: string): Promise<
  ApiResponse<{
    dashboards: Array<Record<string, unknown>>;
    count: number;
  }>
> {
  return fetchCollectionsApi<{
    dashboards: Array<Record<string, unknown>>;
    count: number;
  }>(`/collections/${collectionId}/dashboards`);
}

/**
 * Add a dashboard to a collection
 */
export async function addDashboardToCollection(
  collectionId: string,
  request: CollectionItemAdd
): Promise<ApiResponse<CollectionItem>> {
  return fetchCollectionsApi<CollectionItem>(
    `/collections/${collectionId}/dashboards`,
    {
      method: "POST",
      body: JSON.stringify(request),
    }
  );
}

/**
 * Remove a dashboard from a collection
 */
export async function removeDashboardFromCollection(
  collectionId: string,
  dashboardId: string
): Promise<ApiResponse<{ success: boolean; message: string }>> {
  return fetchCollectionsApi<{ success: boolean; message: string }>(
    `/collections/${collectionId}/dashboards/${dashboardId}`,
    { method: "DELETE" }
  );
}

/**
 * Move a dashboard to a different collection
 */
export async function moveDashboard(
  request: MoveDashboardRequest
): Promise<ApiResponse<{ success: boolean; message: string }>> {
  return fetchCollectionsApi<{ success: boolean; message: string }>(
    `/collections/dashboards/move`,
    {
      method: "POST",
      body: JSON.stringify(request),
    }
  );
}

// ============================================================================
// Collection Permissions
// ============================================================================

/**
 * Get collection permissions
 */
export async function getCollectionPermissions(
  collectionId: string
): Promise<ApiResponse<CollectionPermissionsResponse>> {
  return fetchCollectionsApi<CollectionPermissionsResponse>(
    `/collections/${collectionId}/permissions`
  );
}

/**
 * Update collection permissions
 */
export async function updateCollectionPermissions(
  collectionId: string,
  update: CollectionPermissionUpdate
): Promise<ApiResponse<CollectionPermissionsResponse>> {
  return fetchCollectionsApi<CollectionPermissionsResponse>(
    `/collections/${collectionId}/permissions`,
    {
      method: "PUT",
      body: JSON.stringify(update),
    }
  );
}

// ============================================================================
// Health Check
// ============================================================================

/**
 * Check collections module health
 */
export async function getCollectionsHealth(): Promise<
  ApiResponse<{
    status: "healthy" | "unhealthy";
    database: "connected" | "disconnected";
  }>
> {
  return fetchCollectionsApi<{
    status: "healthy" | "unhealthy";
    database: "connected" | "disconnected";
  }>("/collections/health");
}
