/**
 * TypeScript types for Dashboard Collections module
 */

import type { DashboardAccessLevel } from "./analytics";

// ============================================================================
// Collection Types
// ============================================================================

export interface CollectionCreate {
  name: string;
  description?: string;
  icon?: string;
  parent_id?: string;
  is_public?: boolean;
  position?: number;
}

export interface CollectionUpdate {
  name?: string;
  description?: string;
  icon?: string;
  parent_id?: string;
  is_public?: boolean;
  position?: number;
}

export interface Collection {
  id: string;
  name: string;
  description: string | null;
  icon: string;
  parent_id: string | null;
  owner_id: string | null;
  is_public: boolean;
  position: number;
  created_at: string;
  updated_at: string;
}

export interface CollectionSummary {
  id: string;
  name: string;
  description: string | null;
  icon: string;
  parent_id: string | null;
  is_public: boolean;
  dashboard_count: number;
  child_count: number;
  position: number;
}

// ============================================================================
// Collection Item Types
// ============================================================================

export interface CollectionItemAdd {
  dashboard_id: string;
  position?: number;
}

export interface CollectionItem {
  collection_id: string;
  dashboard_id: string;
  position: number;
  added_at: string;
  added_by: string | null;
  dashboard_name?: string;
  dashboard_description?: string;
}

// ============================================================================
// Collection Permission Types
// ============================================================================

export interface CollectionPermission {
  collection_id: string;
  group_id: string;
  group_name: string | null;
  access_level: DashboardAccessLevel;
  granted_by: string | null;
  granted_at: string;
}

export interface CollectionPermissionsResponse {
  collection_id: string;
  is_public: boolean;
  owner_id: string | null;
  permissions: CollectionPermission[];
}

export interface CollectionPermissionUpdate {
  is_public?: boolean;
  permissions?: Array<{
    group_id: string;
    access_level: DashboardAccessLevel;
  }>;
}

// ============================================================================
// Tree Types
// ============================================================================

export interface DashboardSummaryInCollection {
  id: string;
  name: string;
  description: string | null;
  owner_id: string;
  is_public: boolean;
  is_template: boolean;
  version: number;
  chart_count: number;
  position: number;
  created_at: string;
  updated_at: string;
}

export interface CollectionTreeNode {
  id: string;
  name: string;
  description: string | null;
  icon: string;
  is_public: boolean;
  dashboard_count: number;
  children: CollectionTreeNode[];
  dashboards: DashboardSummaryInCollection[];
}

export interface CollectionTreeResponse {
  collections: CollectionTreeNode[];
  uncategorized_dashboards: DashboardSummaryInCollection[];
}

// ============================================================================
// Move Request Types
// ============================================================================

export interface MoveDashboardRequest {
  dashboard_id: string;
  target_collection_id?: string;
  position?: number;
}

export interface MoveCollectionRequest {
  target_parent_id?: string;
  position?: number;
}

// ============================================================================
// Ancestor Types
// ============================================================================

export interface CollectionAncestor {
  id: string;
  name: string;
  depth: number;
}

export interface CollectionAncestorsResponse {
  ancestors: CollectionAncestor[];
}
