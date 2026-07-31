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

export interface EntityDetail extends Entity {
  feature_views: FeatureViewSummary[];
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
