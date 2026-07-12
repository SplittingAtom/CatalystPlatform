/**
 * TypeScript types for Iceberg table operations.
 * Partitioning, Time Travel, Schema Evolution, and Row-Level Operations.
 */

// ============================================================================
// Schema Evolution Types
// ============================================================================

/**
 * Request to add a new column to a table.
 */
export interface AddColumnRequest {
  name: string;
  data_type: string;
  nullable?: boolean;
  doc?: string;
  after?: string;
}

/**
 * Request to rename a column.
 */
export interface RenameColumnRequest {
  new_name: string;
}

/**
 * Request to update a column's properties.
 * Supports type widening (int->long, float->double), doc updates, and making optional.
 */
export interface UpdateColumnRequest {
  new_type?: string;
  doc?: string;
  make_optional?: boolean;
}

/**
 * Request to reorder a column.
 * Position can be "first" or "after:{column_name}"
 */
export interface ReorderColumnRequest {
  position: string;
}

/**
 * Column definition returned from schema operations.
 */
export interface ColumnDefinition {
  field_id: number;
  name: string;
  type: string;
  nullable: boolean;
  doc?: string;
}

/**
 * Response from schema modification operations.
 */
export interface SchemaUpdateResponse {
  schema: ColumnDefinition[];
  table: string;
}

/**
 * A single schema version from history.
 */
export interface SchemaVersion {
  schema_id: number;
  fields: ColumnDefinition[];
  is_current?: boolean;
}

/**
 * Response from schema history endpoint.
 */
export interface SchemaHistoryResponse {
  table: string;
  schema_count: number;
  schemas: SchemaVersion[];
  current_schema_id?: number;
  schema_versions?: SchemaVersion[];
}

// ============================================================================
// Row-Level Operation Types
// ============================================================================

/**
 * Request to delete rows matching a filter.
 * Requires filter expression and explicit confirmation.
 */
export interface DeleteRowsRequest {
  filter: string;
  confirm: boolean;
}

/**
 * Response from delete rows operation.
 */
export interface DeleteRowsResponse {
  table: string;
  operation: "delete" | "delete_rows";
  filter: string;
  success: boolean;
  // String to preserve 64-bit precision (exceeds JS Number.MAX_SAFE_INTEGER)
  snapshot_id?: string;
  previous_snapshot_id?: string;
  rows_deleted?: number;
}

/**
 * Request to overwrite rows matching a filter.
 * Data format is columnar: {"col1": [...], "col2": [...]}
 */
export interface OverwriteRowsRequest {
  filter: string;
  data: Record<string, unknown[]>;
}

/**
 * Response from overwrite rows operation.
 */
export interface OverwriteRowsResponse {
  table: string;
  operation: "overwrite" | "overwrite_filtered";
  filter: string;
  success: boolean;
  // String to preserve 64-bit precision (exceeds JS Number.MAX_SAFE_INTEGER)
  snapshot_id?: string;
  previous_snapshot_id?: string;
  rows_written?: number;
}

// ============================================================================
// Time Travel Types
// ============================================================================

/**
 * Snapshot information from table metadata.
 * Note: snapshot_id and parent_snapshot_id are strings to preserve 64-bit precision
 * (Iceberg snapshot IDs exceed JavaScript's Number.MAX_SAFE_INTEGER).
 */
export interface SnapshotInfo {
  snapshot_id: string;
  parent_snapshot_id: string | null;
  timestamp_ms: number;
  operation: string | null;
  summary: Record<string, string>;
}

/**
 * Request to rollback table to a specific snapshot.
 * snapshot_id is a string to preserve 64-bit precision.
 */
export interface RollbackRequest {
  snapshot_id: string;
}

/**
 * Response from rollback operation.
 * All snapshot IDs are strings to preserve 64-bit precision.
 */
export interface RollbackResponse {
  table: string;
  previous_snapshot_id: string;
  current_snapshot_id: string;
  rolled_back_to: string;
  success: boolean;
}

/**
 * Options for time travel queries.
 * snapshot_id is a string to preserve 64-bit precision.
 */
export interface TimeTravelOptions {
  snapshot_id?: string;
  as_of?: string; // ISO timestamp
}

// ============================================================================
// Partition Types
// ============================================================================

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
 * Partition field definition.
 */
export interface PartitionField {
  field_id?: number;
  source_column: string;
  transform: PartitionTransform;
  transform_arg?: number;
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
 * Partition spec for a table.
 */
export interface PartitionSpec {
  table: string;
  partition_spec: PartitionField[];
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

// ============================================================================
// Data Exploration Types (with Time Travel)
// ============================================================================

/**
 * Request parameters for data exploration with time travel.
 * snapshot_id is a string to preserve 64-bit precision.
 */
export interface DataExploreParams {
  columns?: string;
  filter?: string[];
  sort?: string;
  limit?: number;
  offset?: number;
  snapshot_id?: string;
  as_of?: string;
}

/**
 * Request body for POST data exploration with time travel.
 * snapshot_id is a string to preserve 64-bit precision.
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
  snapshot_id?: string;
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

// ============================================================================
// Extended Table Metadata
// ============================================================================

/**
 * Comprehensive table metadata including partition and snapshot info.
 * Snapshot IDs are strings to preserve 64-bit precision.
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
  current_snapshot_id: string | null;
  last_updated_ms: number | null;
  snapshot_count: number;
  snapshots: SnapshotInfo[];
}

// ============================================================================
// Type Widening Reference
// ============================================================================

/**
 * Allowed type widenings in Iceberg schema evolution.
 */
export const ALLOWED_TYPE_WIDENINGS: Record<string, string[]> = {
  int: ["long"],
  integer: ["long"],
  float: ["double"],
};

/**
 * Check if a type widening is allowed.
 */
export function isTypeWideningAllowed(
  fromType: string,
  toType: string
): boolean {
  const normalizedFrom = fromType.toLowerCase();
  const normalizedTo = toType.toLowerCase();
  const allowed = ALLOWED_TYPE_WIDENINGS[normalizedFrom];
  return allowed ? allowed.includes(normalizedTo) : false;
}

// ============================================================================
// Column name validation
// ============================================================================

/**
 * Pattern for valid column names: lowercase, starts with letter, alphanumeric + underscore
 */
export const COLUMN_NAME_PATTERN = /^[a-z][a-z0-9_]*$/;

/**
 * Validate a column name.
 */
export function isValidColumnName(name: string): boolean {
  return COLUMN_NAME_PATTERN.test(name);
}

/**
 * Data types available for new columns.
 * "decimal" and "fixed" take parameters (precision/scale, length) collected
 * separately and serialized as decimal(p, s) / fixed[n].
 */
export const ICEBERG_DATA_TYPES = [
  "boolean",
  "int",
  "long",
  "float",
  "double",
  "decimal",
  "string",
  "date",
  "time",
  "timestamp",
  "timestamptz",
  "binary",
  "fixed",
  "uuid",
] as const;

export type IcebergDataType = (typeof ICEBERG_DATA_TYPES)[number];

/**
 * Serialize a picked type + parameters into the Iceberg type string the
 * API accepts (e.g. decimal(10, 2), fixed[16]).
 */
export function serializeIcebergType(
  type: IcebergDataType,
  params?: { precision?: number; scale?: number; length?: number }
): string {
  if (type === "decimal") {
    const precision = params?.precision ?? 38;
    const scale = params?.scale ?? 10;
    return `decimal(${precision}, ${scale})`;
  }
  if (type === "fixed") {
    return `fixed[${params?.length ?? 16}]`;
  }
  return type;
}
