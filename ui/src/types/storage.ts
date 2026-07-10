/**
 * Storage bucket configuration types.
 * These types mirror the backend models in models/storage.py
 */

// ============================================================================
// Enums
// ============================================================================

export type StorageTier = "sandbox" | "bronze" | "silver" | "gold";

export type BucketStatus = "active" | "readonly" | "disabled" | "archive";

export type StorageCategory = "iceberg" | "logs" | "unstructured";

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
  category: StorageCategory;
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
  category?: StorageCategory;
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

export interface ConnectionTestRequest {
  bucket_name: string;
  endpoint: string;
  region?: string;
  warehouse_prefix?: string;
  access_key_id?: string;
  secret_access_key?: string;
}

export interface StorageStatusResponse {
  multi_bucket_enabled: boolean;
  bucket_count: number;
  default_bucket: string | null;
  tier_coverage: Record<StorageTier, boolean>;
}

// ============================================================================
// Category-Specific Config Models
// ============================================================================

export type LogFormat = "jsonl" | "json" | "csv";
export type LogCompression = "gzip" | "zstd" | "none";
export type LogPartition = "date" | "hour" | "month";

export interface LogsStorageConfig {
  configured: boolean;
  bucket_id: string | null;
  bucket_name: string | null;
  retention_days: number;
  log_format: LogFormat;
  compression: LogCompression;
  partition_by: LogPartition;
  sources: Record<string, boolean>;
}

export interface LogsStorageConfigUpdate {
  retention_days?: number;
  log_format?: LogFormat;
  compression?: LogCompression;
  partition_by?: LogPartition;
  sources?: Record<string, boolean>;
}

export interface UnstructuredStorageConfig {
  configured: boolean;
  bucket_id: string | null;
  bucket_name: string | null;
  max_file_size_mb: number;
  allowed_extensions: string[];
  public_read: boolean;
}

export interface UnstructuredStorageConfigUpdate {
  max_file_size_mb?: number;
  allowed_extensions?: string[];
  public_read?: boolean;
}

// ============================================================================
// S3 File Browser Models
// ============================================================================

export interface FormattedSize {
  value: number;
  unit: string; // B, KB, MB, GB, TB
  formatted: string; // e.g., "1.23 GB"
}

export interface BucketFolder {
  name: string; // Display name (last segment)
  prefix: string; // Full prefix for navigation
}

export interface BucketObject {
  key: string; // Full object key
  name: string; // Display name (last segment)
  size: number; // Size in bytes
  size_formatted: FormattedSize;
  last_modified: string; // ISO timestamp
  etag: string; // Content hash
  storage_class: string; // STANDARD, GLACIER, etc.
}

export interface BucketMetrics {
  total_bytes: number;
  total_objects: number;
  size: FormattedSize;
  tiers: StorageTier[];
  status: BucketStatus;
}

export interface BrowseBucketResponse {
  bucket_id: string;
  bucket_name: string; // S3 bucket name
  display_name: string; // Human-friendly name
  prefix: string; // Current prefix being viewed

  // Bucket-level metrics
  metrics: BucketMetrics;

  // Directory contents
  folders: BucketFolder[];
  objects: BucketObject[];

  // Pagination
  is_truncated: boolean;
  next_continuation_token: string | null;
  key_count: number;
}

// ============================================================================
// Iceberg Table Discovery (Scan & Adopt)
// ============================================================================

export interface DiscoveredIcebergTable {
  namespace: string;
  table_name: string;
  metadata_location: string;
  size_bytes: number;
  last_modified: string | null;
  already_registered: boolean;
  metadata_scan_partial?: boolean;
}

export interface ScanIcebergTablesResponse {
  bucket_id: string;
  bucket_name: string;
  warehouse_prefix: string;
  total_discovered: number;
  already_registered_count: number;
  new_count: number;
  tables: DiscoveredIcebergTable[];
}

export interface AdoptIcebergTableItem {
  namespace: string;
  table_name: string;
  metadata_location: string;
}

export interface AdoptIcebergTableResult {
  identifier: string;
  success: boolean;
  error: string | null;
}

export interface AdoptIcebergTablesResponse {
  adopted_count: number;
  failed_count: number;
  results: AdoptIcebergTableResult[];
}
