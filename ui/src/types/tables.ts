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

// =============================================================================
// Schema Evolution Types (Phase 2)
// =============================================================================

/**
 * Request to add a new column to a table.
 */
export interface AddColumnRequest {
  /** Name of the new column (lowercase, starts with letter) */
  name: string;
  /** Iceberg data type (string, long, double, boolean, timestamp, date, etc.) */
  data_type: string;
  /** Whether the column allows nulls (default: true) */
  nullable?: boolean;
  /** Optional documentation string */
  doc?: string;
  /** Column name to insert after (null = append at end) */
  after?: string;
}

/**
 * Request to rename a column.
 */
export interface RenameColumnRequest {
  /** New name for the column */
  new_name: string;
}

/**
 * Request to update a column's type, doc, or nullability.
 * Only type widening is allowed (int→long, float→double).
 */
export interface UpdateColumnRequest {
  /** New data type (only widening allowed) */
  new_type?: string;
  /** New documentation string */
  doc?: string;
  /** If true, make column nullable */
  make_optional?: boolean;
}

/**
 * Request to change a column's position in the schema.
 */
export interface ReorderColumnRequest {
  /** "first" to move to beginning, or column name to insert after */
  position: string;
}

/**
 * A schema field with full metadata.
 */
export interface SchemaField {
  /** Field identifier (preserved during renames) */
  field_id: number;
  /** Field name */
  name: string;
  /** Iceberg data type */
  type: string;
  /** Whether the field allows nulls */
  nullable: boolean;
  /** Optional documentation */
  doc?: string | null;
}

/**
 * A schema version in the history.
 */
export interface SchemaVersion {
  /** Schema version identifier */
  schema_id: number;
  /** Fields in this schema version */
  fields: SchemaField[];
  /** Whether this is the current schema */
  is_current: boolean;
}

/**
 * Schema evolution history for a table.
 */
export interface SchemaHistory {
  /** Table identifier */
  table: string;
  /** Current schema ID */
  current_schema_id: number;
  /** All schema versions */
  schema_versions: SchemaVersion[];
}

/**
 * Result of a schema evolution operation.
 */
export interface SchemaEvolutionResult {
  /** Table identifier */
  table: string;
  /** Operation type */
  operation: string;
  /** Whether operation succeeded */
  success: boolean;
  /** Updated schema */
  schema: SchemaField[];
  /** Additional operation-specific fields */
  [key: string]: unknown;
}

// =============================================================================
// Row-Level Operation Types (Phase 2)
// =============================================================================

/**
 * Request to delete rows matching a filter.
 * Filter is REQUIRED to prevent accidental full deletes.
 */
export interface DeleteRowsRequest {
  /** SQL WHERE clause filter (required) */
  filter: string;
  /** Safety confirmation flag (must be true) */
  confirm: boolean;
}

/**
 * Result of a delete rows operation.
 */
export interface DeleteRowsResult {
  /** Table identifier */
  table: string;
  /** Operation type */
  operation: "delete_rows";
  /** Filter expression used */
  filter: string;
  /** Snapshot ID before delete */
  previous_snapshot_id: number | null;
  /** New snapshot ID after delete */
  snapshot_id: number | null;
  /** Whether operation succeeded */
  success: boolean;
}

/**
 * Request to overwrite rows matching a filter with new data.
 */
export interface OverwriteRowsRequest {
  /** SQL WHERE clause filter (required) */
  filter: string;
  /** Columnar data in format: { column1: [values], column2: [values] } */
  data: Record<string, unknown[]>;
}

/**
 * Result of an overwrite rows operation.
 */
export interface OverwriteRowsResult {
  /** Table identifier */
  table: string;
  /** Operation type */
  operation: "overwrite_filtered";
  /** Filter expression used */
  filter: string;
  /** Number of rows written */
  rows_written: number;
  /** Snapshot ID before overwrite */
  previous_snapshot_id: number | null;
  /** New snapshot ID after overwrite */
  snapshot_id: number | null;
  /** Whether operation succeeded */
  success: boolean;
}
