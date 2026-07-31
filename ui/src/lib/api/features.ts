/**
 * API client for the Features module (Feature Store P1)
 *
 * Thin registry over Iceberg tables: Entities (named join keys) and
 * Feature Views (annotations on existing tables).
 */

import { API_BASE, fetchApi, getAuthToken } from "./client";
import type { ApiResponse } from "./client";
import type {
  Entity,
  EntityCreate,
  EntityDetail,
  EntityListResponse,
  FeatureBadgesResponse,
  FeatureViewCreate,
  FeatureViewDetail,
  FeatureViewListResponse,
  FeatureViewMutationResponse,
  FeatureViewUpdate,
} from "@/types/features";

/**
 * DELETE helper: fetchApi assumes a JSON body, but DELETE endpoints return
 * 204 No Content, so we handle the empty-body success case here.
 */
async function deleteApi(endpoint: string): Promise<ApiResponse<null>> {
  try {
    const headers: Record<string, string> = {};
    const token = getAuthToken();
    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    }

    const response = await fetch(`${API_BASE}${endpoint}`, {
      method: "DELETE",
      headers,
    });

    if (!response.ok) {
      const text = await response.text();
      return { error: text || `HTTP ${response.status}` };
    }

    return { data: null };
  } catch (error) {
    return { error: String(error) };
  }
}

/**
 * Parse an API error payload into a list of human-readable messages.
 * Handles FastAPI shapes: {detail: "..."} and {detail: {errors: [...]}}.
 */
export function parseFeatureApiError(raw: string): string[] {
  try {
    const parsed = JSON.parse(raw);
    const detail = parsed?.detail;
    if (detail && Array.isArray(detail.errors)) {
      return detail.errors.map(String);
    }
    if (typeof detail === "string") {
      return [detail];
    }
  } catch {
    // Not JSON — fall through to the raw text
  }
  return [raw];
}

// ============================================================================
// Entities
// ============================================================================

export async function listFeatureEntities(): Promise<ApiResponse<EntityListResponse>> {
  return fetchApi<EntityListResponse>("/features/entities");
}

export async function getFeatureEntity(name: string): Promise<ApiResponse<EntityDetail>> {
  return fetchApi<EntityDetail>(`/features/entities/${encodeURIComponent(name)}`);
}

export async function createFeatureEntity(body: EntityCreate): Promise<ApiResponse<Entity>> {
  return fetchApi<Entity>("/features/entities", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function deleteFeatureEntity(name: string): Promise<ApiResponse<null>> {
  return deleteApi(`/features/entities/${encodeURIComponent(name)}`);
}

// ============================================================================
// Feature Views
// ============================================================================

export async function listFeatureViews(filters?: {
  entity?: string;
  /** Full "catalog.namespace.table" identifier. */
  table?: string;
}): Promise<ApiResponse<FeatureViewListResponse>> {
  const params = new URLSearchParams();
  if (filters?.entity) {
    params.set("entity", filters.entity);
  }
  if (filters?.table) {
    params.set("table", filters.table);
  }
  const query = params.toString();
  return fetchApi<FeatureViewListResponse>(`/features/views${query ? `?${query}` : ""}`);
}

export async function getFeatureView(
  name: string,
  includeFreshness = false
): Promise<ApiResponse<FeatureViewDetail>> {
  const suffix = includeFreshness ? "?include_freshness=true" : "";
  return fetchApi<FeatureViewDetail>(`/features/views/${encodeURIComponent(name)}${suffix}`);
}

export async function createFeatureView(
  body: FeatureViewCreate
): Promise<ApiResponse<FeatureViewMutationResponse>> {
  return fetchApi<FeatureViewMutationResponse>("/features/views", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function updateFeatureView(
  name: string,
  body: FeatureViewUpdate
): Promise<ApiResponse<FeatureViewMutationResponse>> {
  return fetchApi<FeatureViewMutationResponse>(`/features/views/${encodeURIComponent(name)}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export async function deleteFeatureView(name: string): Promise<ApiResponse<null>> {
  return deleteApi(`/features/views/${encodeURIComponent(name)}`);
}

// ============================================================================
// Badges
// ============================================================================

export async function getFeatureBadges(): Promise<ApiResponse<FeatureBadgesResponse>> {
  return fetchApi<FeatureBadgesResponse>("/features/badges");
}
