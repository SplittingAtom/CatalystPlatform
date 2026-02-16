/**
 * Domain Modeling API client.
 *
 * Provides functions for interacting with the Domain Modeling REST API.
 */

import { getAuthToken } from "./client"
import { getFullTableInfo } from "../api"
import type {
  AvailableTablesResponse,
  Domain,
  DomainCreate,
  DomainExport,
  DomainListFilters,
  DomainListResponse,
  DomainUpdate,
  DomainVersionHistory,
  Entity,
  EntityCreate,
  EntityPositionUpdate,
  EntityUpdate,
  Field,
  FieldCreate,
  FieldReorder,
  FieldUpdate,
  GeneratedSql,
  Metric,
  MetricCreate,
  MetricUpdate,
  MetricValidationResult,
  PublishRequest,
  PublishResult,
  Relationship,
  RelationshipCreate,
  RelationshipSuggestion,
  RelationshipUpdate,
  RollbackRequest,
  TableLink,
  TableLinkCreate,
  TableLinkUpdate,
} from '@/types/domain-modeling'

const API_URL = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000'
const API_BASE = `${API_URL}/api/domains`

// ============================================================================
// Helpers
// ============================================================================

function getHeaders(): HeadersInit {
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
  }

  const authToken = getAuthToken()
  if (authToken) {
    headers['Authorization'] = `Bearer ${authToken}`
  }

  return headers
}

async function fetchWithAuth<T>(
  url: string,
  options: RequestInit = {}
): Promise<T> {
  const response = await fetch(url, {
    ...options,
    headers: {
      ...getHeaders(),
      ...options.headers,
    },
  })

  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }))
    throw new Error(error.detail || `HTTP ${response.status}`)
  }

  return response.json()
}

// ============================================================================
// Health Check
// ============================================================================

export async function getDomainsHealth(): Promise<{
  status: string
  database: string
  feature_enabled: boolean
}> {
  return fetchWithAuth(`${API_BASE}/health`)
}

// ============================================================================
// Available Tables
// ============================================================================

export async function getAvailableTables(catalog: string): Promise<AvailableTablesResponse> {
  return fetchWithAuth(`${API_BASE}/available-tables?catalog=${encodeURIComponent(catalog)}`)
}

// ============================================================================
// Domain CRUD
// ============================================================================

export async function listDomains(
  filters: DomainListFilters = {}
): Promise<DomainListResponse> {
  const params = new URLSearchParams()
  if (filters.scope) params.set('scope', filters.scope)
  if (filters.catalog) params.set('catalog', filters.catalog)
  if (filters.status) params.set('status', filters.status)
  if (filters.visibility) params.set('visibility', filters.visibility)
  if (filters.search) params.set('search', filters.search)
  if (filters.page) params.set('page', filters.page.toString())
  if (filters.limit) params.set('limit', filters.limit.toString())
  if (filters.sort_by) params.set('sort_by', filters.sort_by)
  if (filters.sort_order) params.set('sort_order', filters.sort_order)

  const url = params.toString() ? `${API_BASE}?${params}` : API_BASE
  return fetchWithAuth(url)
}

export async function getDomain(domainId: string): Promise<Domain> {
  return fetchWithAuth(`${API_BASE}/${domainId}`)
}

export async function createDomain(data: DomainCreate): Promise<Domain> {
  return fetchWithAuth(API_BASE, {
    method: 'POST',
    body: JSON.stringify(data),
  })
}

export async function updateDomain(
  domainId: string,
  data: DomainUpdate
): Promise<Domain> {
  return fetchWithAuth(`${API_BASE}/${domainId}`, {
    method: 'PUT',
    body: JSON.stringify(data),
  })
}

export async function deleteDomain(domainId: string): Promise<void> {
  await fetchWithAuth(`${API_BASE}/${domainId}`, { method: 'DELETE' })
}

// ============================================================================
// Entity Operations
// ============================================================================

export async function listEntities(domainId: string): Promise<Entity[]> {
  return fetchWithAuth(`${API_BASE}/${domainId}/entities`)
}

export async function getEntity(domainId: string, entityId: string): Promise<Entity> {
  return fetchWithAuth(`${API_BASE}/${domainId}/entities/${entityId}`)
}

export async function createEntity(
  domainId: string,
  data: EntityCreate
): Promise<Entity> {
  return fetchWithAuth(`${API_BASE}/${domainId}/entities`, {
    method: 'POST',
    body: JSON.stringify(data),
  })
}

export async function updateEntity(
  domainId: string,
  entityId: string,
  data: EntityUpdate
): Promise<Entity> {
  return fetchWithAuth(`${API_BASE}/${domainId}/entities/${entityId}`, {
    method: 'PUT',
    body: JSON.stringify(data),
  })
}

export async function updateEntityPosition(
  domainId: string,
  entityId: string,
  position: EntityPositionUpdate
): Promise<void> {
  await fetchWithAuth(`${API_BASE}/${domainId}/entities/${entityId}/position`, {
    method: 'PATCH',
    body: JSON.stringify(position),
  })
}

export async function deleteEntity(domainId: string, entityId: string): Promise<void> {
  await fetchWithAuth(`${API_BASE}/${domainId}/entities/${entityId}`, {
    method: 'DELETE',
  })
}

// ============================================================================
// Table Link Operations
// ============================================================================

export async function listTableLinks(
  domainId: string,
  entityId: string
): Promise<TableLink[]> {
  return fetchWithAuth(`${API_BASE}/${domainId}/entities/${entityId}/tables`)
}

export async function createTableLink(
  domainId: string,
  entityId: string,
  data: TableLinkCreate
): Promise<TableLink> {
  return fetchWithAuth(`${API_BASE}/${domainId}/entities/${entityId}/tables`, {
    method: 'POST',
    body: JSON.stringify(data),
  })
}

export async function updateTableLink(
  domainId: string,
  entityId: string,
  linkId: string,
  data: TableLinkUpdate
): Promise<TableLink> {
  return fetchWithAuth(
    `${API_BASE}/${domainId}/entities/${entityId}/tables/${linkId}`,
    {
      method: 'PUT',
      body: JSON.stringify(data),
    }
  )
}

export async function deleteTableLink(
  domainId: string,
  entityId: string,
  linkId: string
): Promise<void> {
  await fetchWithAuth(
    `${API_BASE}/${domainId}/entities/${entityId}/tables/${linkId}`,
    { method: 'DELETE' }
  )
}

// ============================================================================
// Relationship Operations
// ============================================================================

export async function listRelationships(
  domainId: string,
  entityId: string
): Promise<Relationship[]> {
  return fetchWithAuth(`${API_BASE}/${domainId}/entities/${entityId}/relationships`)
}

export async function createRelationship(
  domainId: string,
  entityId: string,
  data: RelationshipCreate
): Promise<Relationship> {
  return fetchWithAuth(
    `${API_BASE}/${domainId}/entities/${entityId}/relationships`,
    {
      method: 'POST',
      body: JSON.stringify(data),
    }
  )
}

export async function updateRelationship(
  domainId: string,
  entityId: string,
  relationshipId: string,
  data: RelationshipUpdate
): Promise<Relationship> {
  return fetchWithAuth(
    `${API_BASE}/${domainId}/entities/${entityId}/relationships/${relationshipId}`,
    {
      method: 'PUT',
      body: JSON.stringify(data),
    }
  )
}

export async function deleteRelationship(
  domainId: string,
  entityId: string,
  relationshipId: string
): Promise<void> {
  await fetchWithAuth(
    `${API_BASE}/${domainId}/entities/${entityId}/relationships/${relationshipId}`,
    { method: 'DELETE' }
  )
}

export async function suggestRelationships(
  domainId: string,
  entityId: string
): Promise<RelationshipSuggestion[]> {
  return fetchWithAuth(
    `${API_BASE}/${domainId}/entities/${entityId}/relationships/suggest`
  )
}

// ============================================================================
// Field Operations
// ============================================================================

export async function listFields(
  domainId: string,
  entityId: string
): Promise<Field[]> {
  return fetchWithAuth(`${API_BASE}/${domainId}/entities/${entityId}/fields`)
}

export async function createField(
  domainId: string,
  entityId: string,
  data: FieldCreate
): Promise<Field> {
  return fetchWithAuth(`${API_BASE}/${domainId}/entities/${entityId}/fields`, {
    method: 'POST',
    body: JSON.stringify(data),
  })
}

export async function updateField(
  domainId: string,
  entityId: string,
  fieldId: string,
  data: FieldUpdate
): Promise<Field> {
  return fetchWithAuth(
    `${API_BASE}/${domainId}/entities/${entityId}/fields/${fieldId}`,
    {
      method: 'PUT',
      body: JSON.stringify(data),
    }
  )
}

export async function deleteField(
  domainId: string,
  entityId: string,
  fieldId: string
): Promise<void> {
  await fetchWithAuth(
    `${API_BASE}/${domainId}/entities/${entityId}/fields/${fieldId}`,
    { method: 'DELETE' }
  )
}

export async function reorderFields(
  domainId: string,
  entityId: string,
  data: FieldReorder
): Promise<Field[]> {
  return fetchWithAuth(
    `${API_BASE}/${domainId}/entities/${entityId}/fields/reorder`,
    {
      method: 'PATCH',
      body: JSON.stringify(data),
    }
  )
}

export async function importAllFields(
  domainId: string,
  entityId: string
): Promise<Field[]> {
  return fetchWithAuth(
    `${API_BASE}/${domainId}/entities/${entityId}/fields/import-all`,
    { method: 'POST' }
  )
}

// ============================================================================
// Metric Operations
// ============================================================================

export async function listMetrics(
  domainId: string,
  entityId: string
): Promise<Metric[]> {
  return fetchWithAuth(`${API_BASE}/${domainId}/entities/${entityId}/metrics`)
}

export async function getMetric(
  domainId: string,
  entityId: string,
  metricId: string
): Promise<Metric> {
  return fetchWithAuth(
    `${API_BASE}/${domainId}/entities/${entityId}/metrics/${metricId}`
  )
}

export async function createMetric(
  domainId: string,
  entityId: string,
  data: MetricCreate
): Promise<Metric> {
  return fetchWithAuth(`${API_BASE}/${domainId}/entities/${entityId}/metrics`, {
    method: 'POST',
    body: JSON.stringify(data),
  })
}

export async function updateMetric(
  domainId: string,
  entityId: string,
  metricId: string,
  data: MetricUpdate
): Promise<Metric> {
  return fetchWithAuth(
    `${API_BASE}/${domainId}/entities/${entityId}/metrics/${metricId}`,
    {
      method: 'PUT',
      body: JSON.stringify(data),
    }
  )
}

export async function deleteMetric(
  domainId: string,
  entityId: string,
  metricId: string
): Promise<void> {
  await fetchWithAuth(
    `${API_BASE}/${domainId}/entities/${entityId}/metrics/${metricId}`,
    { method: 'DELETE' }
  )
}

export async function validateMetricExpression(
  domainId: string,
  entityId: string,
  expression: string
): Promise<MetricValidationResult> {
  return fetchWithAuth(
    `${API_BASE}/${domainId}/entities/${entityId}/metrics/validate?expression=${encodeURIComponent(
      expression
    )}`
  )
}

// ============================================================================
// SQL Preview & Publishing
// ============================================================================

export async function previewEntitySql(
  domainId: string,
  entityId: string
): Promise<GeneratedSql> {
  return fetchWithAuth(
    `${API_BASE}/${domainId}/entities/${entityId}/preview-sql`
  )
}

export async function publishDomain(
  domainId: string,
  request: PublishRequest = {}
): Promise<PublishResult> {
  return fetchWithAuth(`${API_BASE}/${domainId}/publish`, {
    method: 'POST',
    body: JSON.stringify(request),
  })
}

export async function getVersionHistory(
  domainId: string
): Promise<DomainVersionHistory> {
  return fetchWithAuth(`${API_BASE}/${domainId}/versions`)
}

export async function rollbackDomain(
  domainId: string,
  version: number,
  request: RollbackRequest = {}
): Promise<void> {
  await fetchWithAuth(`${API_BASE}/${domainId}/rollback/${version}`, {
    method: 'POST',
    body: JSON.stringify(request),
  })
}

// ============================================================================
// Export/Import
// ============================================================================

export async function exportDomain(domainId: string): Promise<DomainExport> {
  return fetchWithAuth(`${API_BASE}/${domainId}/export`)
}

export async function importDomain(
  data: DomainExport,
  targetCatalog?: string,
  targetNamespace?: string
): Promise<Domain> {
  const params = new URLSearchParams()
  if (targetCatalog) params.set('target_catalog', targetCatalog)
  if (targetNamespace) params.set('target_namespace', targetNamespace)

  const url = params.toString() ? `${API_BASE}/import?${params}` : `${API_BASE}/import`
  return fetchWithAuth(url, {
    method: 'POST',
    body: JSON.stringify(data),
  })
}

// ============================================================================
// Table Columns (for relationship editor)
// ============================================================================

export interface TableColumnInfo {
  identifier: string
  columns: Array<{
    field_id: number
    name: string
    type: string
    nullable: boolean
  }>
}

/**
 * Get columns for a table identifier using the catalog API.
 * Handles nested namespaces like "catalog.namespace.subns.table"
 */
export async function getTableColumns(tableIdentifier: string): Promise<TableColumnInfo> {
  const parts = tableIdentifier.split('.')
  if (parts.length < 3) {
    throw new Error(`Invalid table identifier: ${tableIdentifier}`)
  }
  // First part is catalog, last part is table, middle parts form the namespace
  const catalog = parts[0]
  const table = parts[parts.length - 1]
  const namespace = parts.slice(1, -1).join('.')

  const result = await getFullTableInfo(catalog, namespace, table)
  if (!result.data) {
    throw new Error(result.error || 'Failed to fetch table info')
  }

  return {
    identifier: tableIdentifier,
    columns: result.data.schema,
  }
}
