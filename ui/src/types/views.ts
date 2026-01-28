/**
 * TypeScript types for Views module
 *
 * Apache Iceberg Views provide a way to save and share SQL queries as named,
 * reusable objects within the catalog hierarchy.
 */

// ============================================================================
// Enums
// ============================================================================

export type ViewVisibility = "private" | "group" | "public";

export type ChangeType = "create" | "update" | "restore";

// ============================================================================
// Schema Types (Iceberg format)
// ============================================================================

export interface ViewField {
  id: number;
  name: string;
  type: string;
  required: boolean;
  doc?: string;
}

export interface ViewSchema {
  schemaId: number;
  type: "struct";
  fields: ViewField[];
}

// ============================================================================
// Group Access Types
// ============================================================================

export interface ViewGroupAccess {
  group_id: string;
  group_name: string;
  granted_at: string;
  granted_by?: string;
}

// ============================================================================
// Tag Types
// ============================================================================

export interface ViewTag {
  id: string;
  name: string;
  usage_count: number;
}

export interface TagSuggestion {
  name: string;
  usage_count: number;
}

// ============================================================================
// Version Types
// ============================================================================

export interface ViewVersionDetail {
  version_id: number;
  sql: string;
  schema_id: number;
  change_type: ChangeType;
  created_by: string;
  created_by_name?: string;
  created_at: string;
  change_reason?: string;
}

export interface ViewVersionHistory {
  view_id: string;
  current_version: number;
  versions: ViewVersionDetail[];
}

// ============================================================================
// View Types
// ============================================================================

export interface ViewSummary {
  id: string;
  view_uuid: string;
  name: string;
  catalog: string;
  namespace: string;
  identifier: string;
  description?: string;
  owner_id: string;
  owner_name?: string;
  visibility: ViewVisibility;
  is_starred: boolean;
  star_count: number;
  execution_count: number;
  version: number;
  tags: ViewTag[];
  created_at: string;
  updated_at: string;
}

export interface View {
  id: string;
  view_uuid: string;
  name: string;
  catalog: string;
  namespace: string;
  identifier: string;
  sql: string;
  description?: string;
  schema: ViewField[];
  version: number;
  owner_id: string;
  owner_name?: string;
  visibility: ViewVisibility;
  groups: ViewGroupAccess[];
  is_starred: boolean;
  star_count: number;
  execution_count: number;
  tags: ViewTag[];
  created_at: string;
  updated_at: string;
}

// ============================================================================
// Request Types
// ============================================================================

export interface ViewCreate {
  name: string;
  catalog: string;
  namespace: string;
  sql: string;
  description?: string;
  visibility?: ViewVisibility;
  group_ids?: string[];
  tags?: string[];
}

export interface ViewUpdate {
  sql?: string;
  description?: string;
  visibility?: ViewVisibility;
  group_ids?: string[];
  tags?: string[];
  change_reason?: string;
}

// ============================================================================
// List/Filter Types
// ============================================================================

export type ViewScope = "all" | "my" | "starred" | "public";

export interface ViewListFilters {
  scope?: ViewScope;
  catalog?: string;
  namespace?: string;
  visibility?: ViewVisibility;
  owner_id?: string;
  tags?: string[];
  search?: string;
  starred_only?: boolean;
  page?: number;
  limit?: number;
  sort_by?: "updated" | "created" | "name" | "stars" | "executions";
  sort_order?: "asc" | "desc";
}

export interface ViewListResponse {
  views: ViewSummary[];
  total: number;
  page: number;
  limit: number;
  has_more: boolean;
}

// ============================================================================
// Data Types
// ============================================================================

export interface ViewDataResponse {
  schema: Array<{ name: string; type: string }>;
  data: Record<string, unknown[]>;
  row_count: number;
  truncated: boolean;
}

// ============================================================================
// Visibility Metadata
// ============================================================================

export const VISIBILITY_LABELS: Record<ViewVisibility, string> = {
  private: "Private",
  group: "Group",
  public: "Public",
};

export const VISIBILITY_DESCRIPTIONS: Record<ViewVisibility, string> = {
  private: "Only you can see this view",
  group: "Members of selected groups can see this view",
  public: "Anyone in the organization can see this view",
};

// ============================================================================
// Health Check Types
// ============================================================================

export interface ViewsHealthResponse {
  status: string;
  database: string;
  feature_enabled: boolean;
}
