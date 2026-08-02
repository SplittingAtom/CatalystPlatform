/**
 * TypeScript types for the Features module (Feature Store P1)
 *
 * The feature store is a thin registry over Iceberg tables:
 * - Entities are named join keys (composite / ordered keys are first-class)
 * - Feature Views are annotations on existing tables (entity, event-time
 *   column, feature columns, TTL) — the datalake stays the single copy
 *   of the data.
 */

// ============================================================================
// Shared
// ============================================================================

/** Naming rule for entities, feature views, and key columns. */
export const FEATURE_NAME_PATTERN = /^[a-z][a-z0-9_]*$/;

/** Reference to an Iceberg table. `namespace` is the dotted catalog-qualified
 *  namespace (e.g. "nyc.taxi"). */
export interface FeatureTableRef {
  namespace: string;
  name: string;
}

export interface ValidationWarning {
  code: string;
  message: string;
  details?: Record<string, unknown>;
}

// ============================================================================
// Entity Types
// ============================================================================

export interface Entity {
  id: string;
  name: string;
  description?: string | null;
  key_columns: string[];
  created_by: string;
  created_at: string;
  feature_view_count: number;
}

export interface DatasetSummary {
  id: string;
  name: string;
  output: DatasetOutput;
  status: DatasetStatus;
  row_count?: number | null;
  created_by: string;
  created_at: string;
}

export interface EntityDetail extends Entity {
  feature_views: FeatureViewSummary[];
  training_datasets: DatasetSummary[];
  /** Unregistered tables sharing every key column ("register?" hints). */
  candidate_tables: string[];
  /** True when the candidate scan hit its time budget (partial list). */
  candidate_scan_truncated?: boolean;
}

export interface EntityCreate {
  name: string;
  description?: string;
  key_columns: string[];
}

export interface EntityListResponse {
  entities: Entity[];
  total: number;
}

// ============================================================================
// Feature View Types
// ============================================================================

export interface FeatureColumn {
  name: string;
  description?: string | null;
}

export interface FeatureViewSummary {
  id: string;
  name: string;
  entity: string;
  table: FeatureTableRef;
  event_time_column: string;
  feature_column_names: string[];
  ttl_seconds?: number | null;
  owner?: string | null;
}

export interface FeatureView {
  id: string;
  name: string;
  entity: string;
  entity_id: string;
  key_columns: string[];
  table: FeatureTableRef;
  event_time_column: string;
  feature_columns: FeatureColumn[];
  ttl_seconds?: number | null;
  description?: string | null;
  owner?: string | null;
  tags: string[];
  online_enabled: boolean;
  created_at: string;
  updated_at: string;
}

export interface FeatureFreshness {
  max_event_time?: string | null;
  age_seconds?: number | null;
  within_ttl?: boolean | null;
  computed_from: string;
}

export interface FeatureViewDetail extends FeatureView {
  freshness?: FeatureFreshness | null;
  used_by_training_datasets: number;
}

// ============================================================================
// Request Types
// ============================================================================

export interface FeatureViewCreate {
  name: string;
  entity: string;
  table: FeatureTableRef;
  event_time_column: string;
  feature_columns: FeatureColumn[];
  ttl_days?: number;
  description?: string;
  owner?: string;
  tags?: string[];
}

export interface FeatureViewUpdate {
  event_time_column?: string;
  feature_columns?: FeatureColumn[];
  ttl_days?: number | null;
  description?: string | null;
  owner?: string | null;
  tags?: string[];
}

// ============================================================================
// Response Envelopes
// ============================================================================

export interface FeatureViewListResponse {
  views: FeatureViewSummary[];
  total: number;
}

export interface FeatureViewMutationResponse {
  view: FeatureView;
  warnings: ValidationWarning[];
}

export interface FeatureBadge {
  /** Full "catalog.namespace.table" identifier. */
  table: string;
  view_name: string;
  entity_name: string;
}

export interface FeatureBadgesResponse {
  badges: FeatureBadge[];
}

// ============================================================================
// Training Datasets (P2)
// ============================================================================

export type SpineType = "table" | "sql";

export interface Spine {
  type: SpineType;
  /** table spine: full "catalog.namespace.table" identifier. */
  identifier?: string;
  /** sql spine: query producing (entity keys…, spine_ts [, labels…]). */
  sql?: string;
  timestamp_column: string;
}

export interface DatasetViewRef {
  view: string;
  /** Column subset; omitted selects every view column. */
  columns?: string[];
}

export interface DatasetOutput {
  type: "iceberg";
  /** Dotted "catalog.namespace". */
  namespace: string;
  table: string;
}

export type DatasetStatus =
  | "pending"
  | "building"
  | "ready"
  | "failed"
  | "cancelling"
  | "cancelled";

export interface TrainingDataset {
  id: string;
  name: string;
  spine: Spine;
  feature_view_refs: { view_id: string; view_name: string; columns: string[] }[];
  snapshot_pins: Record<string, number | null>;
  output: DatasetOutput;
  status: DatasetStatus;
  row_count?: number | null;
  error_message?: string | null;
  build_job_id?: string | null;
  created_by: string;
  created_at: string;
  updated_at?: string | null;
  completed_at?: string | null;
}

export interface PinHealth {
  table: string;
  snapshot_id?: number | null;
  live: boolean;
}

export interface TrainingDatasetDetail extends TrainingDataset {
  build_report: {
    sql?: string;
    generator_warnings?: ValidationWarning[];
    spine_warnings?: ValidationWarning[];
    regenerate?: boolean;
  };
  pin_health: PinHealth[];
  pins_live?: number | null;
  pins_total?: number | null;
  regenerable?: boolean | null;
}

export interface TrainingDatasetListResponse {
  datasets: TrainingDataset[];
  total: number;
}

export interface TrainingDatasetCreate {
  name: string;
  spine: Spine;
  feature_views: DatasetViewRef[];
  output: DatasetOutput;
  timeout_seconds?: number;
}

export interface TrainingDatasetPreviewRequest {
  spine: Spine;
  feature_views: DatasetViewRef[];
  limit?: number;
}

export interface TrainingDatasetPreviewResponse {
  schema: { name: string; type: string }[];
  data: Record<string, unknown[]>;
  row_count: number;
  warnings: ValidationWarning[];
  generated_sql: string;
}
