/**
 * Storage bucket configuration types.
 * These types mirror the backend models in models/storage.py
 */

// ============================================================================
// Enums
// ============================================================================

export type StorageTier = "sandbox" | "bronze" | "silver" | "gold";

export type BucketStatus = "active" | "readonly" | "disabled" | "archive";

// ============================================================================
// Storage Bucket Models
// ============================================================================

export interface StorageBucket {
  id: string; // UUID
  name: string;
  bucket_name: string;
  endpoint: string;
  region: string;
  tiers: StorageTier[];
  priority: number;
  warehouse_prefix: string;
  description: string | null;
  metadata: Record<string, unknown>;
  status: BucketStatus;
  is_default: boolean;
  has_custom_credentials: boolean;
  created_at: string;
  updated_at: string;
}

export interface StorageBucketCreate {
  name: string;
  bucket_name: string;
  endpoint: string;
  region?: string;
  tiers?: StorageTier[];
  priority?: number;
  warehouse_prefix?: string;
  description?: string;
  metadata?: Record<string, unknown>;
  access_key_id?: string;
  secret_access_key?: string;
  is_default?: boolean;
}

export interface StorageBucketUpdate {
  name?: string;
  tiers?: StorageTier[];
  priority?: number;
  status?: BucketStatus;
  warehouse_prefix?: string;
  is_default?: boolean;
  description?: string;
  metadata?: Record<string, unknown>;
  change_reason?: string;
}

// ============================================================================
// Namespace Override Models
// ============================================================================

export interface NamespaceBucketOverride {
  id: number;
  namespace_pattern: string;
  bucket_id: string; // UUID
  bucket_name: string | null;
  priority: number;
  description: string | null;
  created_at: string;
}

export interface NamespaceBucketOverrideCreate {
  namespace_pattern: string;
  bucket_id: string; // UUID
  priority?: number;
  description?: string;
}

// ============================================================================
// Bucket Resolution Models
// ============================================================================

export interface BucketResolution {
  bucket_id: string;
  bucket_name: string;
  endpoint: string;
  warehouse_prefix: string;
  warehouse_path: string;
  region: string;
  resolution_method: "override" | "tier" | "default";
}

// ============================================================================
// History Models
// ============================================================================

export interface StorageBucketHistoryItem {
  id: number;
  bucket_id: string;
  version: number;
  change_type: "create" | "update" | "delete";
  changed_by: string;
  changed_at: string;
  change_reason: string | null;
  previous_config: Record<string, unknown> | null;
  new_config: Record<string, unknown> | null;
}

// ============================================================================
// Response Models
// ============================================================================

export interface StorageBucketListResponse {
  buckets: StorageBucket[];
  total: number;
}

export interface NamespaceOverrideListResponse {
  overrides: NamespaceBucketOverride[];
  total: number;
}

export interface BucketConnectivityTestResult {
  success: boolean;
  message: string;
  latency_ms: number | null;
  bucket_exists: boolean | null;
  can_read: boolean | null;
  can_write: boolean | null;
}

export interface StorageStatusResponse {
  multi_bucket_enabled: boolean;
  bucket_count: number;
  default_bucket: string | null;
  tier_coverage: Record<StorageTier, boolean>;
}
