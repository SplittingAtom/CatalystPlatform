/**
 * TypeScript types for Iceberg table features.
 * Phase 1: Partitioning and Time Travel
 */

// =============================================================================
// Partitioning Types
// =============================================================================

/**
 * Supported partition transform types.
 *
 * - identity: Exact value (no transformation)
 * - year: Extract year from timestamp/date
 * - month: Extract year-month from timestamp/date
 * - day: Extract year-month-day from timestamp/date
 * - hour: Extract year-month-day-hour from timestamp
 * - bucket: Hash into N buckets
 * - truncate: Truncate to width W
 */
export type PartitionTransform =
  | "identity"
  | "year"
  | "month"
  | "day"
  | "hour"
  | "bucket"
  | "truncate";

/**
 * A single partition field definition.
 */
export interface PartitionField {
  /** The source column being partitioned */
  source_column: string;
  /** The partition transform type */
  transform: PartitionTransform;
  /** For bucket/truncate, the transform argument (N or W) */
  transform_arg?: number;
  /** The partition field name (auto-generated if not specified) */
  name?: string;
}

/**
 * Partition field as returned from API with additional metadata.
 */
export interface PartitionFieldInfo extends PartitionField {
  /** Partition field identifier */
  field_id: number;
}

/**
 * Complete partition specification for a table.
 */
export interface PartitionSpec {
  /** Table identifier */
  table: string;
  /** List of partition fields */
  partition_spec: PartitionFieldInfo[];
  /** Whether the table is partitioned */
  is_partitioned: boolean;
}

/**
 * Request to create a partitioned table.
 */
export interface CreatePartitionedTableRequest {
  catalog: {
    name: string;
    description?: string;
  };
  namespace: {
    name: string;
    quality: "bronze" | "silver" | "gold";
    description?: string;
  };
  table: {
    name: string;
    fields: Array<{
      name: string;
      data_type: string;
      nullable?: boolean;
      description?: string;
    }>;
    description?: string;
    partition_by?: PartitionField[];
  };
}

// =============================================================================
// Time Travel Types
// =============================================================================

/**
 * A table snapshot (version).
 */
export interface TableSnapshot {
  /** Unique snapshot identifier */
  snapshot_id: number;
  /** Parent snapshot ID (null for first snapshot) */
  parent_snapshot_id: number | null;
  /** Timestamp when snapshot was created (ms since epoch) */
  timestamp_ms: number;
  /** Operation that created this snapshot (append, overwrite, delete, etc.) */
  operation: string | null;
  /** Additional metadata about the snapshot */
  summary: Record<string, string>;
}

/**
 * Time travel query options.
 * Only one of snapshot_id or as_of should be specified.
 */
export interface TimeTravelOptions {
  /** Query at a specific snapshot ID */
  snapshot_id?: number;
  /** Query as of a specific timestamp (ISO format) */
  as_of?: string;
}

/**
 * Request to rollback a table to a previous snapshot.
 */
export interface RollbackRequest {
  /** Snapshot ID to rollback to */
  snapshot_id: number;
}

/**
 * Result of a rollback operation.
 */
export interface RollbackResult {
  /** Table identifier */
  table: string;
  /** Snapshot ID before rollback */
  previous_snapshot_id: number | null;
  /** Current snapshot ID after rollback */
  current_snapshot_id: number | null;
  /** The snapshot that was rolled back to */
  rolled_back_to: number;
  /** Whether the operation succeeded */
  success: boolean;
}

// =============================================================================
// Data Exploration Types (with Time Travel)
// =============================================================================

/**
 * Request parameters for data exploration with time travel.
 */
export interface DataExploreParams {
  /** Comma-separated column names to select */
  columns?: string;
  /** Filters in format column:operator:value */
  filter?: string[];
  /** Comma-separated columns (prefix with - for desc) */
  sort?: string;
  /** Maximum rows to return */
  limit?: number;
  /** Offset for pagination */
  offset?: number;
  /** Query at specific snapshot ID */
  snapshot_id?: number;
  /** Query as of ISO timestamp */
  as_of?: string;
}

/**
 * Request body for POST data exploration with time travel.
 */
export interface DataExploreRequest {
  filters?: Array<{
    column: string;
    operator: string;
    value?: string | number | boolean | string[];
  }>;
  columns?: string[];
  sort_by?: string[];
  sort_desc?: boolean[];
  limit?: number;
  offset?: number;
  /** Query at specific snapshot ID */
  snapshot_id?: number;
  /** Query as of ISO timestamp */
  as_of?: string;
}

/**
 * Response from data exploration endpoint.
 */
export interface DataExploreResponse {
  table: string;
  schema: Array<{
    name: string;
    type: string;
  }>;
  data: Record<string, unknown[]>;
  row_count: number;
  total_count: number;
  limit: number;
  offset: number;
}

// =============================================================================
// Extended Table Metadata
// =============================================================================

/**
 * Comprehensive table metadata including partition and snapshot info.
 */
export interface TableMetadata {
  identifier: string;
  catalog: string;
  namespace: string;
  table: string;
  location: string;
  properties: Record<string, string>;
  schema: Array<{
    field_id: number;
    name: string;
    type: string;
    nullable: boolean;
  }>;
  current_snapshot_id: number | null;
  last_updated_ms: number | null;
  snapshot_count: number;
  snapshots: TableSnapshot[];
}
