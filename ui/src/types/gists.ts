/**
 * TypeScript types for Gists module
 */

// ============================================================================
// Enums
// ============================================================================

export type GistVisibility = "private" | "group" | "public";

export type GistLanguage =
  | "sql"
  | "python"
  | "json"
  | "yaml"
  | "javascript"
  | "typescript"
  | "markdown"
  | "text"
  | "bash"
  | "toml"
  | "xml"
  | "csv";

export type ChangeType = "create" | "update" | "restore";

// ============================================================================
// Group Access Types
// ============================================================================

export interface GistGroupAccess {
  group_id: string;
  group_name: string;
  granted_at: string;
  granted_by?: string;
}

// ============================================================================
// Tag Types
// ============================================================================

export interface GistTag {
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

export interface GistVersion {
  id: string;
  gist_id: string;
  version: number;
  title: string;
  description?: string;
  language: GistLanguage;
  content: string;
  change_type: ChangeType;
  changed_by?: string;
  changed_by_name?: string;
  changed_at: string;
  change_reason?: string;
}

// ============================================================================
// Gist Types
// ============================================================================

export interface GistSummary {
  id: string;
  title: string;
  description?: string;
  language: GistLanguage;
  owner_id: string;
  owner_name?: string;
  owner_email?: string;
  visibility: GistVisibility;
  is_starred: boolean;
  star_count: number;
  fork_of?: string;
  version: number;
  view_count: number;
  tags: GistTag[];
  created_at: string;
  updated_at: string;
}

export interface Gist {
  id: string;
  title: string;
  description?: string;
  language: GistLanguage;
  content: string;
  owner_id: string;
  owner_name?: string;
  owner_email?: string;
  visibility: GistVisibility;
  groups: GistGroupAccess[];
  is_starred: boolean;
  star_count: number;
  fork_of?: string;
  version: number;
  view_count: number;
  tags: GistTag[];
  created_at: string;
  updated_at: string;
}

// ============================================================================
// Request Types
// ============================================================================

export interface GistCreate {
  title: string;
  description?: string;
  language: GistLanguage;
  content: string;
  visibility: GistVisibility;
  group_ids?: string[];
  tags: string[];
}

export interface GistUpdate {
  title?: string;
  description?: string;
  language?: GistLanguage;
  content?: string;
  visibility?: GistVisibility;
  group_ids?: string[];
  tags?: string[];
  change_reason?: string;
}

// ============================================================================
// List/Filter Types
// ============================================================================

export type GistScope = "my" | "starred" | "group" | "public";

export interface GistListFilters {
  scope: GistScope;
  group_ids?: string[];
  tags?: string[];
  language?: GistLanguage;
  search?: string;
  page?: number;
  limit?: number;
  sort_by?: "updated" | "created" | "title" | "stars";
  sort_order?: "asc" | "desc";
}

export interface GistListResponse {
  gists: GistSummary[];
  total: number;
  page: number;
  limit: number;
  has_more: boolean;
}

// ============================================================================
// Language Metadata
// ============================================================================

export const LANGUAGE_LABELS: Record<GistLanguage, string> = {
  sql: "SQL",
  python: "Python",
  json: "JSON",
  yaml: "YAML",
  javascript: "JavaScript",
  typescript: "TypeScript",
  markdown: "Markdown",
  text: "Plain Text",
  bash: "Bash",
  toml: "TOML",
  xml: "XML",
  csv: "CSV",
};

// ============================================================================
// Visibility Metadata
// ============================================================================

export const VISIBILITY_LABELS: Record<GistVisibility, string> = {
  private: "Private",
  group: "Group",
  public: "Public",
};

export const VISIBILITY_DESCRIPTIONS: Record<GistVisibility, string> = {
  private: "Only you can see this gist",
  group: "Members of selected groups can see this gist",
  public: "Anyone in the organization can see this gist",
};

// ============================================================================
// Saved Queries Integration
// ============================================================================

/**
 * Prefix for folder tags when saving queries as gists.
 * Folders are stored as tags with this prefix (e.g., "folder-analytics").
 */
export const FOLDER_TAG_PREFIX = "folder-";
