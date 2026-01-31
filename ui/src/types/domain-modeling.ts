/**
 * Domain Modeling module TypeScript types.
 *
 * The Domain Modeling module provides a semantic layer for creating Business Entities
 * that abstract physical Iceberg tables into logical business concepts.
 */

// ============================================================================
// Enums
// ============================================================================

export type DomainVisibility = 'private' | 'group' | 'public'
export type DomainStatus = 'draft' | 'published' | 'archived'
export type TableRole = 'primary' | 'dimension' | 'fact' | 'bridge'
export type JoinType = 'inner' | 'left' | 'right' | 'full'
export type Cardinality = 'one_to_one' | 'one_to_many' | 'many_to_one' | 'many_to_many'
export type MetricAggregation = 'sum' | 'avg' | 'count' | 'min' | 'max' | 'none'
export type ChangeType = 'create' | 'update' | 'publish' | 'rollback'

// ============================================================================
// Domain Models
// ============================================================================

export interface DomainGroupAccess {
  group_id: string
  group_name: string | null
  granted_at: string
  granted_by: string | null
}

export interface DomainSummary {
  id: string
  name: string
  namespace: string
  display_name: string
  description: string | null
  catalog: string
  owner_id: string
  owner_name: string | null
  visibility: DomainVisibility
  status: DomainStatus
  version: number
  entity_count: number
  created_at: string
  updated_at: string
}

export interface Domain extends DomainSummary {
  groups: DomainGroupAccess[]
}

export interface DomainCreate {
  name: string
  namespace: string
  display_name: string
  description?: string
  catalog: string
  visibility?: DomainVisibility
  group_ids?: string[]
}

export interface DomainUpdate {
  display_name?: string
  description?: string
  visibility?: DomainVisibility
  group_ids?: string[]
  status?: DomainStatus
}

export interface DomainListFilters {
  scope?: 'all' | 'my' | 'public'
  catalog?: string
  status?: DomainStatus
  visibility?: DomainVisibility
  search?: string
  page?: number
  limit?: number
  sort_by?: 'updated' | 'created' | 'name'
  sort_order?: 'asc' | 'desc'
}

export interface DomainListResponse {
  domains: DomainSummary[]
  total: number
  page: number
  limit: number
  has_more: boolean
}

// ============================================================================
// Entity Models
// ============================================================================

export interface Entity {
  id: string
  domain_id: string
  name: string
  display_name: string
  description: string | null
  icon: string | null
  color: string | null
  primary_table_id: string | null
  position_x: number
  position_y: number
  field_count: number
  metric_count: number
  table_link_count: number
  created_at: string
  updated_at: string
}

export interface EntityCreate {
  name: string
  display_name: string
  description?: string
  icon?: string
  color?: string
  position_x?: number
  position_y?: number
}

export interface EntityUpdate {
  display_name?: string
  description?: string
  icon?: string
  color?: string
  primary_table_id?: string
}

export interface EntityPositionUpdate {
  position_x: number
  position_y: number
}

// ============================================================================
// Table Link Models
// ============================================================================

export interface TableLink {
  id: string
  entity_id: string
  table_identifier: string
  alias: string
  role: TableRole
  primary_key: string[]
  position_x: number
  position_y: number
  created_at: string
}

export interface TableLinkCreate {
  table_identifier: string
  alias: string
  role?: TableRole
  primary_key?: string[]
  position_x?: number
  position_y?: number
}

export interface TableLinkUpdate {
  role?: TableRole
  primary_key?: string[]
  position_x?: number
  position_y?: number
}

// ============================================================================
// Relationship Models
// ============================================================================

export interface Relationship {
  id: string
  entity_id: string
  source_table_id: string
  target_table_id: string
  source_columns: string[]
  target_columns: string[]
  join_type: JoinType
  cardinality: Cardinality
  created_at: string
}

export interface RelationshipCreate {
  source_table_id: string
  target_table_id: string
  source_columns: string[]
  target_columns: string[]
  join_type?: JoinType
  cardinality?: Cardinality
}

export interface RelationshipUpdate {
  source_columns?: string[]
  target_columns?: string[]
  join_type?: JoinType
  cardinality?: Cardinality
}

export interface RelationshipSuggestion {
  source_table_id: string
  target_table_id: string
  source_column: string
  target_column: string
  confidence: number
  reason: string
}

// ============================================================================
// Field Models
// ============================================================================

export interface Field {
  id: string
  entity_id: string
  name: string
  display_name: string
  description: string | null
  source_table_id: string | null
  source_column: string | null
  expression: string | null  // SQL expression for computed fields
  data_type: string
  is_dimension: boolean
  is_visible: boolean
  format: string | null
  sort_order: number
  created_at: string
}

export interface FieldCreate {
  name: string
  display_name: string
  description?: string
  source_table_id?: string  // Required for column fields
  source_column?: string    // Required for column fields
  expression?: string       // SQL expression for computed fields
  data_type: string
  is_dimension?: boolean
  is_visible?: boolean
  format?: string
  sort_order?: number
}

export interface FieldUpdate {
  display_name?: string
  description?: string
  expression?: string  // SQL expression for computed fields
  is_dimension?: boolean
  is_visible?: boolean
  format?: string
  sort_order?: number
}

export interface FieldReorder {
  field_ids: string[]
}

// ============================================================================
// Metric Models
// ============================================================================

export interface Metric {
  id: string
  entity_id: string
  name: string
  display_name: string
  description: string | null
  expression: string
  data_type: string
  format: string | null
  aggregation: MetricAggregation
  is_additive: boolean
  filters: Record<string, unknown> | null
  depends_on: string[]
  sort_order: number
  created_at: string
  updated_at: string
}

export interface MetricCreate {
  name: string
  display_name: string
  description?: string
  expression: string
  data_type?: string
  format?: string
  aggregation?: MetricAggregation
  is_additive?: boolean
  filters?: Record<string, unknown>
  sort_order?: number
}

export interface MetricUpdate {
  display_name?: string
  description?: string
  expression?: string
  data_type?: string
  format?: string
  aggregation?: MetricAggregation
  is_additive?: boolean
  filters?: Record<string, unknown>
  sort_order?: number
}

export interface MetricValidationResult {
  valid: boolean
  sql: string | null
  errors: string[]
  warnings: string[]
  referenced_columns: string[]
  referenced_metrics: string[]
}

export interface MetricPreviewResult {
  value: number | null
  formatted_value: string | null
  sample_size: number
  error: string | null
}

// ============================================================================
// Generated View Models
// ============================================================================

export interface GeneratedView {
  id: string
  domain_id: string
  entity_id: string
  view_identifier: string
  generated_sql: string
  schema: SchemaField[]
  version: number
  generated_at: string
}

export interface GeneratedSql {
  entity_id: string
  entity_name: string
  view_identifier: string
  sql: string
  schema: SchemaField[]
}

export interface SchemaField {
  name: string
  type: string
  description?: string
  is_metric?: boolean
}

// ============================================================================
// Version Models
// ============================================================================

export interface DomainVersion {
  id: string
  domain_id: string
  version: number
  change_type: ChangeType
  change_reason: string | null
  created_by: string
  created_by_name: string | null
  created_at: string
}

export interface DomainVersionHistory {
  domain_id: string
  current_version: number
  versions: DomainVersion[]
}

// ============================================================================
// Publishing Models
// ============================================================================

export interface PublishRequest {
  change_reason?: string
}

export interface PublishResult {
  success: boolean
  domain_id: string
  version: number
  views_created: string[]
  views_updated: string[]
  errors: string[]
}

export interface RollbackRequest {
  reason?: string
}

// ============================================================================
// Export/Import Models
// ============================================================================

export interface EntityExport {
  name: string
  display_name: string
  description: string | null
  icon: string | null
  color: string | null
  position_x: number
  position_y: number
  table_links: Record<string, unknown>[]
  relationships: Record<string, unknown>[]
  fields: Record<string, unknown>[]
  metrics: Record<string, unknown>[]
}

export interface DomainExport {
  name: string
  namespace: string
  display_name: string
  description: string | null
  catalog: string
  visibility: DomainVisibility
  entities: EntityExport[]
  version: number
  exported_at: string
}

// ============================================================================
// Available Tables
// ============================================================================

export interface TableInfo {
  identifier: string
  catalog: string
  namespace: string
  name: string
  column_count: number
  row_count?: number
}

export interface AvailableTablesResponse {
  catalog: string
  tables: TableInfo[]
}

// ============================================================================
// Table Column (for schema info)
// ============================================================================

export interface TableColumn {
  field_id: number
  name: string
  type: string
  nullable: boolean
}

// ============================================================================
// React Flow Types
// ============================================================================

export interface EntityNodeData {
  entity: Entity
  isSelected: boolean
  onSelect: (id: string) => void
  onDelete: (id: string) => void
}

// Outgoing join info for inline display in table tiles
export interface OutgoingJoin {
  relationship: Relationship
  targetAlias: string
  targetRole: TableRole
}

export interface TableNodeData {
  tableLink: TableLink
  entityId: string
  entityColor: string
  columns: TableColumn[]
  isSelected: boolean
  hasNoRelationships?: boolean  // true if table has no joins (would cause CROSS JOIN)
  outgoingJoins: OutgoingJoin[]  // joins where this table is the source
  onSelect: (tableLinkId: string) => void
  onDelete: (tableLinkId: string) => void
  onEditRelationship: (relationshipId: string) => void
  onDeleteRelationship: (relationshipId: string) => void
}

export interface RelationshipEdgeData {
  relationship: Relationship
  sourceAlias: string
  targetAlias: string
  onEdit: (id: string) => void
  onDelete: (id: string) => void
}

export interface CanvasState {
  zoom: number
  position: { x: number; y: number }
  selectedEntityId: string | null
  selectedTableLinkId: string | null
}

// ============================================================================
// UI State Types
// ============================================================================

export interface DomainCanvasState {
  domain: Domain | null
  entities: Entity[]
  tableLinks: Record<string, TableLink[]>
  relationships: Record<string, Relationship[]>
  tableColumns: Record<string, TableColumn[]>
  fields: Record<string, Field[]>
  metrics: Record<string, Metric[]>
  selectedEntityId: string | null
  selectedTableLinkId: string | null
  loading: boolean
  error: string | null
}
