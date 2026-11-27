/**
 * API client for Catalyst AI Datalake
 *
 * Auth token management is centralized in ./api/client.ts.
 * This file re-exports it for backward compatibility.
 */

import {
  API_BASE,
  RUST_API_BASE,
  setAuthToken,
  getAuthToken,
  setTokenRefreshFn,
  fetchApi as sharedFetchApi,
} from "./api/client";
import type { ApiResponse } from "./api/client";

export { setAuthToken, getAuthToken, setTokenRefreshFn, API_BASE };
export type { ApiResponse };

// Local alias so the rest of this file can reference getToken()
// (used by FormData upload functions that can't use fetchApi).
function getToken(): string | null {
  return getAuthToken();
}

// ============================================================================
// Request Deduplication
// ============================================================================

// Cache for in-flight requests to deduplicate concurrent calls
const pendingRequests = new Map<string, Promise<ApiResponse<unknown>>>();

/**
 * Deduplicate concurrent requests with the same cache key.
 * Multiple calls with the same key will share the same in-flight promise.
 */
function deduplicatedFetch<T>(
  cacheKey: string,
  fetchFn: () => Promise<ApiResponse<T>>
): Promise<ApiResponse<T>> {
  const existing = pendingRequests.get(cacheKey);
  if (existing) {
    return existing as Promise<ApiResponse<T>>;
  }

  const promise = fetchFn().finally(() => {
    pendingRequests.delete(cacheKey);
  });

  pendingRequests.set(cacheKey, promise as Promise<ApiResponse<unknown>>);
  return promise;
}

async function fetchApi<T>(
  endpoint: string,
  options?: RequestInit
): Promise<ApiResponse<T>> {
  return sharedFetchApi<T>(endpoint, options);
}

// Health & Info
export interface HealthCheck {
  healthy: boolean;
  error?: string | null;
}

export interface ValkeyHealth extends HealthCheck {
  enabled: boolean;
  host?: string;
  port?: number;
  version?: string;
  memory_used?: string;
}

export interface HealthResponse {
  status: string;
  error?: string;
  checks: {
    app_db?: HealthCheck;
    catalog_db?: HealthCheck;
    valkey?: ValkeyHealth;
  };
  circuits: Record<string, { state?: string }>;
}

export async function getHealth() {
  return fetchApi<HealthResponse>("/health");
}

export interface ApiBuildInfo {
  service: string;
  version: string;
  git_sha: string;
  image_built_at: string | null;
  started_at: string;
  uptime_seconds: number;
  hostname: string;
  in_cluster: boolean;
  python_version: string;
  dependencies: Record<string, string>;
  catalog_backend: string;
}

export async function getApiBuildInfo() {
  return fetchApi<ApiBuildInfo>("/health/build");
}

export interface UiBuildInfo {
  service: string;
  git_sha: string;
  image_built_at: string | null;
  started_at: string;
  uptime_seconds: number;
  node_version: string;
}

/** Fetches the UI server's own build info (same-origin, not the Python API). */
export async function getUiBuildInfo(): Promise<ApiResponse<UiBuildInfo>> {
  try {
    const resp = await fetch("/api/build-info", { cache: "no-store" });
    if (!resp.ok) {
      return { error: `UI build info unavailable (HTTP ${resp.status})` };
    }
    return { data: (await resp.json()) as UiBuildInfo };
  } catch (error) {
    return {
      error:
        error instanceof Error ? error.message : "UI build info unavailable",
    };
  }
}

export async function getInfo() {
  return fetchApi<{
    s3_endpoint: string;
    warehouse: string;
    bucket: string;
    catalog_name: string;
  }>("/info");
}

export interface StorageInfo {
  bucket: string;
  total_bytes: number;
  object_count: number;
  size: {
    value: number;
    unit: string;
    formatted: string;
  };
  error?: string;
}

export async function getStorage() {
  return fetchApi<StorageInfo>("/storage");
}

export async function getStorageBreakdown(options?: { refresh?: boolean }) {
  const qs = options?.refresh ? "?refresh=true" : "";
  return fetchApi<{
    multi_bucket_enabled: boolean;
    total_bytes: number;
    total_objects: number;
    total_size: {
      value: number;
      unit: string;
      formatted: string;
    };
    buckets: Array<{
      bucket_id?: string;
      bucket: string;
      name?: string;
      tiers?: string[];
      is_default?: boolean;
      status?: string;
      total_bytes: number;
      object_count: number;
      size: {
        value: number;
        unit: string;
        formatted: string;
      };
      error?: string | null;
      truncated?: boolean;
      reachable?: boolean | null;
      stale?: boolean;
      last_good_at?: string | null;
    }>;
    error?: string;
    fallback_error?: string;
    last_updated_at?: string | null;
    refresh_interval_seconds?: number | null;
    truncated?: boolean;
    stale?: boolean;
    compute_error?: string;
  }>(`/storage/breakdown${qs}`);
}

// Namespaces
export async function getNamespaces() {
  return fetchApi<{ namespaces: string[] }>("/namespaces");
}

export async function createNamespace(catalogName: string, namespaceName: string, quality: string = "bronze") {
  return fetchApi<{ namespace: string }>("/namespaces", {
    method: "POST",
    body: JSON.stringify({
      catalog: { name: catalogName },
      namespace: { name: namespaceName, quality },
    }),
  });
}

// Tables
export async function getTables() {
  return fetchApi<{ tables: string[] }>("/tables");
}

export async function getTablesInNamespace(namespace: string) {
  return fetchApi<{ tables: string[]; namespace: string }>(`/tables/${namespace}`);
}

export async function getTableSchema(namespace: string, table: string) {
  return fetchApi<{ schema: Array<{ name: string; type: string }> }>(
    `/tables/${namespace}/${table}/schema`
  );
}

export async function getTableMetadata(namespace: string, table: string) {
  return fetchApi<{
    identifier: string;
    location: string;
    properties: Record<string, string>;
  }>(`/tables/${namespace}/${table}/metadata`);
}

export async function getCatalogTree() {
  // Deduplicate concurrent requests (common when multiple components mount)
  return deduplicatedFetch(
    "getCatalogTree",
    () => fetchApi<{
      tree: Record<string, { namespaces: Record<string, { tables: string[]; quality?: "sandbox" | "bronze" | "silver" | "gold" }> }>;
    }>("/tables/catalog/tree")
  );
}

export interface CatalogInfo {
  catalog: string;
  namespace_count: number;
  table_count: number;
  namespaces: Array<{ name: string; table_count: number }>;
}

export interface NamespaceInfo {
  namespace: string;
  catalog: string;
  namespace_name: string;
  properties: Record<string, string>;
  table_count: number;
  tables: Array<{
    name: string;
    location?: string;
    // String to preserve 64-bit precision (exceeds JS Number.MAX_SAFE_INTEGER)
    current_snapshot_id?: string;
    last_updated_ms?: number;
    error?: string;
  }>;
}

export interface FullTableInfo {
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
  // String to preserve 64-bit precision (exceeds JS Number.MAX_SAFE_INTEGER)
  current_snapshot_id: string | null;
  last_updated_ms: number | null;
  snapshot_count: number;
  snapshots: Array<{
    // Strings to preserve 64-bit precision
    snapshot_id: string;
    parent_snapshot_id: string | null;
    timestamp_ms: number;
    operation: string | null;
    summary: Record<string, string>;
  }>;
}

export async function getCatalogInfo(catalogName: string) {
  return fetchApi<CatalogInfo>(`/tables/catalog/${catalogName}`);
}

export interface CatalogStorageInfo {
  catalog: string;
  total_bytes: number;
  object_count: number;
  table_count: number;
  size: {
    value: number;
    unit: string;
    formatted: string;
  };
}

export async function getCatalogStorage(catalogName: string) {
  return fetchApi<CatalogStorageInfo>(`/tables/catalog/${catalogName}/storage`);
}

export async function getNamespaceInfo(catalogName: string, namespaceName: string) {
  return fetchApi<NamespaceInfo>(`/tables/catalog/${catalogName}/${namespaceName}`);
}

export async function getFullTableInfo(catalogName: string, namespaceName: string, table: string) {
  return fetchApi<FullTableInfo>(`/tables/catalog/${catalogName}/${namespaceName}/${table}`);
}

export async function getTableRowCount(domain: string, database: string, table: string) {
  return fetchApi<QueryResult & { total_count: number }>(
    `/data/${domain}/${database}/${table}?limit=0`
  );
}

// Namespace Properties (Iceberg REST Catalog)
export async function updateNamespaceProperties(
  catalogName: string,
  namespaceName: string,
  updates: Record<string, string>,
  removals: string[] = []
) {
  return fetchApi<{ updated: string[]; removed: string[]; missing: string[] }>(
    `/v1/${catalogName}/namespaces/${namespaceName}/properties`,
    {
      method: "POST",
      body: JSON.stringify({ updates, removals }),
    }
  );
}

// Query
export interface QueryResult {
  schema: Array<{ name: string; type: string }>;
  data: Record<string, unknown[]>;
  row_count: number;
  execution_time_ms?: number;
}

export async function executeSql(sql: string) {
  return fetchApi<QueryResult>("/query/sql", {
    method: "POST",
    body: JSON.stringify({ sql }),
  });
}

// Paginated SQL Query
export interface PaginatedQueryResult extends QueryResult {
  total_count: number;
  page: number;
  page_size: number;
}

export async function executeSqlPaginated(
  sql: string,
  limit: number = 100,
  offset: number = 0,
  sortColumn?: string,
  sortDirection?: "asc" | "desc",
): Promise<ApiResponse<PaginatedQueryResult>> {
  return fetchApi<PaginatedQueryResult>("/query/sql/paginated", {
    method: "POST",
    body: JSON.stringify({
      sql,
      limit,
      offset,
      sort_column: sortColumn ?? null,
      sort_direction: sortDirection ?? "asc",
    }),
  });
}

// Column Statistics
export interface ColumnStats {
  column: string;
  data_type: string;
  count: number;
  null_count: number;
  distinct_count: number | null;
  min: number | null;
  max: number | null;
  mean: number | null;
  stddev: number | null;
  top_values: Array<[string, number]> | null;
  histogram: { bins: number[]; counts: number[] } | null;
}

export async function getColumnStats(
  sql: string,
  column: string,
): Promise<ApiResponse<ColumnStats>> {
  return fetchApi<ColumnStats>("/query/sql/column-stats", {
    method: "POST",
    body: JSON.stringify({ sql, column }),
  });
}

// Rust Flight HTTP API (high-performance data plane)

/**
 * Execute SQL via Rust Flight HTTP endpoint.
 * Uses DataFusion for query execution - handles large datasets better than Python.
 */
/** How many times a "busy" (429) DataFusion response is retried (CAT-259). */
export const RUST_BUSY_MAX_ATTEMPTS = 3;
const RUST_BUSY_MIN_WAIT_MS = 500;
const RUST_BUSY_MAX_WAIT_MS = 5000;

export interface RustQueryOptions {
  /** Called before each automatic retry after a 429 "engine busy" response. */
  onBusyRetry?: (attempt: number, waitMs: number) => void;
  /** Injectable for tests. */
  sleep?: (ms: number) => Promise<void>;
}

function retryAfterMs(response: Response): number {
  const seconds = Number(response.headers.get("Retry-After"));
  const ms = Number.isFinite(seconds) && seconds > 0 ? seconds * 1000 : 1000;
  return Math.min(Math.max(ms, RUST_BUSY_MIN_WAIT_MS), RUST_BUSY_MAX_WAIT_MS);
}

export async function executeSqlViaRust(
  sql: string,
  options: RustQueryOptions = {},
): Promise<ApiResponse<QueryResult>> {
  const sleep = options.sleep ?? ((ms: number) => new Promise<void>((r) => setTimeout(r, ms)));
  try {
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
    };

    // Add auth token if available
    if (getToken()) {
      headers["Authorization"] = `Bearer ${getToken()}`;
    }

    for (let attempt = 1; ; attempt++) {
      const response = await fetch(`${RUST_API_BASE}/query`, {
        method: "POST",
        headers,
        body: JSON.stringify({ sql }),
      });

      // A saturated DataFusion pod sheds load with 429 + Retry-After (CAT-259).
      if (response.status === 429 && attempt < RUST_BUSY_MAX_ATTEMPTS) {
        const waitMs = retryAfterMs(response);
        options.onBusyRetry?.(attempt, waitMs);
        await sleep(waitMs);
        continue;
      }

      if (!response.ok) {
        const errorData = await response.json().catch(() => null);
        const fallback = response.status === 429
          ? "The DataFusion engine is busy. Please try again in a moment."
          : `HTTP ${response.status}`;
        const errorMessage = errorData?.error || fallback;
        return { error: errorMessage };
      }

      const data = await response.json();
      // Map execution_time_ms to match Python API response format
      return {
        data: {
          schema: data.schema.map((col: { name: string; type: string }) => ({
            name: col.name,
            type: col.type,
          })),
          data: data.data,
          row_count: data.row_count,
          execution_time_ms: data.execution_time_ms,
        },
      };
    }
  } catch (error) {
    return { error: String(error) };
  }
}

// EXPLAIN Query
export interface ExplainResult {
  plan: string;
  execution_time_ms?: number;
  analyze: boolean;
}

export async function explainSql(sql: string, analyze = false): Promise<ApiResponse<ExplainResult>> {
  return fetchApi<ExplainResult>("/query/explain", {
    method: "POST",
    body: JSON.stringify({ sql, analyze }),
  });
}

/**
 * Get execution plan via Rust DataFusion HTTP endpoint.
 */
export async function explainSqlViaRust(sql: string, analyze = false): Promise<ApiResponse<ExplainResult>> {
  try {
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
    };

    if (getToken()) {
      headers["Authorization"] = `Bearer ${getToken()}`;
    }

    const response = await fetch(`${RUST_API_BASE}/explain`, {
      method: "POST",
      headers,
      body: JSON.stringify({ sql, analyze }),
    });

    if (!response.ok) {
      const errorData = await response.json().catch(() => null);
      const errorMessage = errorData?.error || `HTTP ${response.status}`;
      return { error: errorMessage };
    }

    const data = await response.json();
    return { data };
  } catch (error) {
    return { error: String(error) };
  }
}

// Create Table As Select (CTAS)
export interface PartitionFieldDefinition {
  source_column: string;
  transform: "identity" | "year" | "month" | "day" | "hour" | "bucket" | "truncate";
  transform_arg?: number;
}

export interface CTASRequest {
  sql: string;
  target_table: string;
  mode: "create" | "replace" | "append";
  description?: string;
  partition_by?: PartitionFieldDefinition[];
}

export interface CTASResponse {
  success: boolean;
  table: string;
  rows_written: number;
  schema: Array<{ name: string; type: string }>;
  error?: string;
}

export async function createTableFromQuery(
  request: CTASRequest
): Promise<ApiResponse<CTASResponse>> {
  return fetchApi<CTASResponse>("/query/ctas", {
    method: "POST",
    body: JSON.stringify(request),
  });
}

export async function queryTable(
  namespace: string,
  table: string,
  limit: number = 1000
) {
  return fetchApi<QueryResult>(`/query/${namespace}/${table}?limit=${limit}`);
}

// Data Exploration
export async function exploreData(
  domain: string,
  database: string,
  table: string,
  params?: {
    columns?: string;
    filter?: string[];
    sort?: string;
    limit?: number;
    offset?: number;
  }
) {
  const searchParams = new URLSearchParams();
  if (params?.columns) searchParams.set("columns", params.columns);
  if (params?.filter) params.filter.forEach((f) => searchParams.append("filter", f));
  if (params?.sort) searchParams.set("sort", params.sort);
  if (params?.limit) searchParams.set("limit", String(params.limit));
  if (params?.offset) searchParams.set("offset", String(params.offset));

  const query = searchParams.toString();
  return fetchApi<QueryResult & { total_count: number }>(
    `/data/${domain}/${database}/${table}${query ? `?${query}` : ""}`
  );
}

// Logs
export async function getLogs(source: "api" | "ui" | "workload" = "api", lines: number = 100) {
  return fetchApi<{ lines: string[]; count: number; source: string }>(
    `/logs?source=${source}&lines=${lines}`
  );
}

// Workload Logging
export type WorkloadModule = "catalog" | "ingestion" | "query";

export async function logWorkload(
  module: WorkloadModule,
  action: string,
  details?: Record<string, unknown>
) {
  return fetchApi<{ success: boolean; logged?: object; error?: string }>(
    "/logs/workload",
    {
      method: "POST",
      body: JSON.stringify({ module, action, details }),
    }
  );
}

// Ingestion
export async function previewFile(file: File, fileType: string, limit: number = 100, delimiter: string = ",") {
  const formData = new FormData();
  formData.append("file", file);

  const headers: Record<string, string> = {};
  if (getToken()) {
    headers["Authorization"] = `Bearer ${getToken()}`;
  }

  const response = await fetch(
    `${API_BASE}/ingest/preview?file_type=${fileType}&limit=${limit}&delimiter=${encodeURIComponent(delimiter)}`,
    {
      method: "POST",
      headers,
      body: formData,
    }
  );

  if (!response.ok) {
    return { error: await response.text() };
  }
  return { data: await response.json() };
}

export async function ingestFile(
  namespace: string,
  table: string,
  file: File,
  fileType: string,
  mode: "append" | "overwrite" = "append"
) {
  const formData = new FormData();
  formData.append("file", file);

  const headers: Record<string, string> = {};
  if (getToken()) {
    headers["Authorization"] = `Bearer ${getToken()}`;
  }

  const response = await fetch(
    `${API_BASE}/ingest/${namespace}/${table}/${fileType}?mode=${mode}`,
    {
      method: "POST",
      headers,
      body: formData,
    }
  );

  if (!response.ok) {
    return { error: await response.text() };
  }
  return { data: await response.json() };
}

// Bulk Ingestion
export interface BulkPreviewItem {
  file: string;
  table_name?: string;
  schema?: Array<{ name: string; type: string }>;
  rows?: number;
  columns?: number;
  error?: string;
}

export interface BulkImportResult {
  file: string;
  table?: string;
  rows?: number;
  columns?: number;
  error?: string;
}

export async function bulkPreview(files: File[]) {
  const formData = new FormData();
  files.forEach((file) => formData.append("files", file));

  const headers: Record<string, string> = {};
  if (getToken()) {
    headers["Authorization"] = `Bearer ${getToken()}`;
  }

  const response = await fetch(`${API_BASE}/ingest/bulk/preview`, {
    method: "POST",
    headers,
    body: formData,
  });

  if (!response.ok) {
    return { error: await response.text() };
  }
  return { data: await response.json() as { previews: BulkPreviewItem[] } };
}

export async function bulkIngest(
  files: File[],
  domain: string,
  database: string,
  quality: string = "bronze"
) {
  const formData = new FormData();
  files.forEach((file) => formData.append("files", file));

  const headers: Record<string, string> = {};
  if (getToken()) {
    headers["Authorization"] = `Bearer ${getToken()}`;
  }

  const response = await fetch(
    `${API_BASE}/ingest/bulk?domain=${encodeURIComponent(domain)}&database=${encodeURIComponent(database)}&quality=${encodeURIComponent(quality)}`,
    {
      method: "POST",
      headers,
      body: formData,
    }
  );

  if (!response.ok) {
    return { error: await response.text() };
  }
  return {
    data: await response.json() as {
      domain: string;
      database: string;
      quality: string;
      imported: BulkImportResult[];
      errors: BulkImportResult[];
      total_tables: number;
      total_errors: number;
    },
  };
}

export interface BulkMergeResult {
  domain: string;
  database: string;
  table: string;
  quality: string;
  total_rows: number;
  total_columns: number;
  files_merged: number;
  file_details: { file: string; rows: number }[];
  errors: { file: string; error: string }[];
}

export async function bulkMergeIngest(
  files: File[],
  domain: string,
  database: string,
  tableName: string,
  quality: string = "bronze",
  mode: string = "overwrite",
  partition_by?: PartitionFieldDefinition[]
) {
  const formData = new FormData();
  files.forEach((file) => formData.append("files", file));

  const headers: Record<string, string> = {};
  if (getToken()) {
    headers["Authorization"] = `Bearer ${getToken()}`;
  }

  const params = new URLSearchParams({
    domain,
    database,
    table_name: tableName,
    quality,
    mode,
  });

  // Add partition_by as JSON string if provided
  if (partition_by && partition_by.length > 0) {
    params.set("partition_by", JSON.stringify(partition_by));
  }

  const response = await fetch(
    `${API_BASE}/ingest/bulk/merge?${params}`,
    {
      method: "POST",
      headers,
      body: formData,
    }
  );

  if (!response.ok) {
    return { error: await response.text() };
  }
  return {
    data: await response.json() as BulkMergeResult,
  };
}

// ============================================================================
// Server-Side Source Ingestion (file paths, directories, APIs)
// ============================================================================

export type ServerSourceType = "file" | "directory" | "api" | "application";

export interface ServerSourceConfig {
  source_type: ServerSourceType;
  // File/directory source
  source_path?: string;
  file_pattern?: string;
  recursive?: boolean;
  // API source
  source_url?: string;
  headers?: Record<string, string>;
  json_path?: string;
  timeout?: number;
  // Application source
  app_name?: string;
  app_url?: string;
  app_token?: string;
  app_endpoint?: string;
  entity_filter?: string;
  // Options
  normalize_columns?: boolean;
}

export interface ServerSourcePreviewResult {
  schema: Array<{ name: string; type: string }>;
  data: Record<string, unknown[]>;
  total_rows: number;
  preview_rows: number;
  source_type: ServerSourceType;
  path?: string;
  url?: string;
  file_pattern?: string;
  files_found?: string[];
}

export interface ServerSourceIngestResult {
  rows_ingested: number;
  table: string;
  source_type: ServerSourceType;
}

export interface AllowedPathsResult {
  allowed_paths: string[];
  note: string;
}

/**
 * Get list of allowed paths for server-side file ingestion.
 */
export async function getServerAllowedPaths(): Promise<ApiResponse<AllowedPathsResult>> {
  return fetchApi<AllowedPathsResult>("/ingest/server/allowed-paths");
}

/**
 * Preview data from a server-side source (file, directory, or API).
 */
export async function previewServerSource(
  config: ServerSourceConfig,
  limit: number = 100
): Promise<ApiResponse<ServerSourcePreviewResult>> {
  return fetchApi<ServerSourcePreviewResult>("/ingest/server/preview", {
    method: "POST",
    body: JSON.stringify({ ...config, limit }),
  });
}

/**
 * Ingest data from a server-side source into an Iceberg table.
 */
export async function ingestFromServerSource(
  namespace: string,
  tableName: string,
  config: ServerSourceConfig,
  mode: "append" | "overwrite" = "append",
  createTable: boolean = false,
  quality: "bronze" | "silver" | "gold" | "sandbox" = "bronze"
): Promise<ApiResponse<ServerSourceIngestResult>> {
  return fetchApi<ServerSourceIngestResult>(
    `/ingest/server/${namespace}/${tableName}`,
    {
      method: "POST",
      body: JSON.stringify({
        ...config,
        mode,
        create_table: createTable,
        quality,
      }),
    }
  );
}

// ============================================================================
// Configuration V2 API
// ============================================================================

import type {
  ConfigItem,
  ConfigCreate,
  ConfigUpdate,
  ConfigRollbackRequest,
  ConfigListResponse,
  ConfigHistoryItem,
  FeatureFlag,
  FeatureFlagCreate,
  FeatureFlagUpdate,
  FeatureFlagListResponse,
  AuditLogListResponse,
  ConfigStatus,
  ReloadResponse,
} from "@/types/config";

// Configuration CRUD
export async function listConfigs(environment: string = "production") {
  return fetchApi<ConfigListResponse>(
    `/config/v2?environment=${encodeURIComponent(environment)}`
  );
}

export async function getConfigItem(key: string, environment: string = "production") {
  return fetchApi<ConfigItem>(
    `/config/v2/${encodeURIComponent(key)}?environment=${encodeURIComponent(environment)}`
  );
}

export async function createConfig(config: ConfigCreate) {
  return fetchApi<ConfigItem>("/config/v2", {
    method: "POST",
    body: JSON.stringify(config),
  });
}

export async function updateConfig(
  key: string,
  update: ConfigUpdate,
  environment: string = "production"
) {
  return fetchApi<ConfigItem>(
    `/config/v2/${encodeURIComponent(key)}?environment=${encodeURIComponent(environment)}`,
    {
      method: "PUT",
      body: JSON.stringify(update),
    }
  );
}

export async function deleteConfig(key: string, environment: string = "production") {
  const response = await fetch(
    `${API_BASE}/config/v2/${encodeURIComponent(key)}?environment=${encodeURIComponent(environment)}`,
    {
      method: "DELETE",
    }
  );

  if (!response.ok) {
    return { error: await response.text() };
  }
  return { data: { success: true } };
}

// Configuration History
export async function getConfigHistory(
  key: string,
  environment?: string,
  limit: number = 50
) {
  const params = new URLSearchParams();
  if (environment) params.set("environment", environment);
  params.set("limit", String(limit));

  return fetchApi<ConfigHistoryItem[]>(
    `/config/v2/${encodeURIComponent(key)}/history?${params.toString()}`
  );
}

export async function getConfigVersion(key: string, version: number) {
  return fetchApi<ConfigHistoryItem>(
    `/config/v2/${encodeURIComponent(key)}/version/${version}`
  );
}

export async function rollbackConfig(
  key: string,
  rollback: ConfigRollbackRequest,
  environment: string = "production"
) {
  return fetchApi<ConfigItem>(
    `/config/v2/${encodeURIComponent(key)}/rollback?environment=${encodeURIComponent(environment)}`,
    {
      method: "POST",
      body: JSON.stringify(rollback),
    }
  );
}

// Configuration Status & Cache
export async function getConfigStatus() {
  return fetchApi<ConfigStatus>("/config/v2/status");
}

export async function reloadConfig(key?: string) {
  const params = key ? `?key=${encodeURIComponent(key)}` : "";
  return fetchApi<ReloadResponse>(`/config/v2/reload${params}`, {
    method: "POST",
  });
}

// Feature Flags
export async function listFeatureFlags() {
  return fetchApi<FeatureFlagListResponse>("/config/v2/flags");
}

export async function getFeatureFlag(key: string) {
  return fetchApi<FeatureFlag>(`/config/v2/flags/${encodeURIComponent(key)}`);
}

export async function createFeatureFlag(flag: FeatureFlagCreate) {
  return fetchApi<FeatureFlag>("/config/v2/flags", {
    method: "POST",
    body: JSON.stringify(flag),
  });
}

export async function updateFeatureFlag(key: string, update: FeatureFlagUpdate) {
  return fetchApi<FeatureFlag>(
    `/config/v2/flags/${encodeURIComponent(key)}`,
    {
      method: "PUT",
      body: JSON.stringify(update),
    }
  );
}

export async function toggleFeatureFlag(key: string) {
  return fetchApi<FeatureFlag>(
    `/config/v2/flags/${encodeURIComponent(key)}/toggle`,
    {
      method: "POST",
    }
  );
}

export async function deleteFeatureFlag(key: string) {
  const response = await fetch(
    `${API_BASE}/config/v2/flags/${encodeURIComponent(key)}`,
    {
      method: "DELETE",
    }
  );

  if (!response.ok) {
    return { error: await response.text() };
  }
  return { data: { success: true } };
}

// Audit Log
export async function getAuditLog(params?: {
  entity_type?: string;
  entity_key?: string;
  limit?: number;
  offset?: number;
}) {
  const searchParams = new URLSearchParams();
  if (params?.entity_type) searchParams.set("entity_type", params.entity_type);
  if (params?.entity_key) searchParams.set("entity_key", params.entity_key);
  if (params?.limit) searchParams.set("limit", String(params.limit));
  if (params?.offset) searchParams.set("offset", String(params.offset));

  const query = searchParams.toString();
  return fetchApi<AuditLogListResponse>(`/config/v2/audit${query ? `?${query}` : ""}`);
}

// ============================================================================
// Authentication API
// ============================================================================

import type {
  AuthStatus,
  CurrentUser,
  ModuleListResponse,
  PermissionMatrix,
  UserListResponse,
  RoleListResponse,
  GroupListResponse,
  ServiceAccountListResponse,
  User,
  Role,
  Group,
  ServiceAccount,
  ServiceAccountWithKey,
  UserCreate,
  UserUpdate,
  RoleCreate,
  RoleUpdate,
  GroupCreate,
  GroupUpdate,
  ServiceAccountCreate,
} from "@/types/auth";

// Auth Status
export async function getAuthStatus() {
  return fetchApi<AuthStatus>("/auth/status");
}

// Current User
export async function getCurrentUser(token?: string) {
  const headers: Record<string, string> = {};
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  return fetchApi<CurrentUser>("/auth/me", { headers });
}

export async function getMyPermissions(token?: string) {
  const headers: Record<string, string> = {};
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  return fetchApi<PermissionMatrix>("/auth/permissions", { headers });
}

export async function syncUser(token: string) {
  return fetchApi<{ id: string; email: string; is_new_user: boolean; is_super_admin: boolean }>(
    "/auth/sync",
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`,
      },
    }
  );
}

export async function logout(token?: string) {
  const headers: Record<string, string> = {};
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  return fetchApi<{ success: boolean }>("/auth/logout", {
    method: "POST",
    headers,
  });
}

// User Management
export async function listUsers(params?: {
  limit?: number;
  offset?: number;
  include_inactive?: boolean;
}, token?: string) {
  const searchParams = new URLSearchParams();
  if (params?.limit) searchParams.set("limit", String(params.limit));
  if (params?.offset) searchParams.set("offset", String(params.offset));
  if (params?.include_inactive) searchParams.set("include_inactive", "true");

  const query = searchParams.toString();
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;

  return fetchApi<UserListResponse>(`/users${query ? `?${query}` : ""}`, { headers });
}

export async function getUser(userId: string, token?: string) {
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;
  return fetchApi<User>(`/users/${userId}`, { headers });
}

export async function createUser(user: UserCreate, token?: string) {
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;
  return fetchApi<User>("/users", {
    method: "POST",
    body: JSON.stringify(user),
    headers,
  });
}

export async function updateUser(userId: string, update: UserUpdate, token?: string) {
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;
  return fetchApi<User>(`/users/${userId}`, {
    method: "PUT",
    body: JSON.stringify(update),
    headers,
  });
}

export async function deleteUser(userId: string, opts?: { hard?: boolean; token?: string }) {
  const headers: Record<string, string> = {};
  if (opts?.token) headers["Authorization"] = `Bearer ${opts.token}`;
  const qs = opts?.hard ? "?hard=true" : "";
  return fetchApi<{ success: boolean; message: string; hard: boolean }>(
    `/users/${userId}${qs}`,
    {
      method: "DELETE",
      headers,
    },
  );
}

/** Admin: set a user's password. Reset flow; does not require the user's current password. */
export async function adminSetUserPassword(userId: string, password: string) {
  return fetchApi<null>(`/users/${userId}/password`, {
    method: "PUT",
    body: JSON.stringify({ password }),
  });
}

/** Self-service: change your own password. Verifies current password before update. */
export async function changeOwnPassword(currentPassword: string, newPassword: string) {
  return fetchApi<null>("/auth/change-password", {
    method: "POST",
    body: JSON.stringify({
      current_password: currentPassword,
      new_password: newPassword,
    }),
  });
}

// Role Management
export async function listModules(token?: string) {
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;
  return fetchApi<ModuleListResponse>("/modules", { headers });
}

export async function listRoles(token?: string) {
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;
  return fetchApi<RoleListResponse>("/roles", { headers });
}

export async function getRole(roleId: string, token?: string) {
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;
  return fetchApi<Role>(`/roles/${roleId}`, { headers });
}

export async function createRole(role: RoleCreate, token?: string) {
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;
  return fetchApi<Role>("/roles", {
    method: "POST",
    body: JSON.stringify(role),
    headers,
  });
}

export async function updateRole(roleId: string, update: RoleUpdate, token?: string) {
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;
  return fetchApi<Role>(`/roles/${roleId}`, {
    method: "PUT",
    body: JSON.stringify(update),
    headers,
  });
}

export async function deleteRole(roleId: string, token?: string) {
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;
  return fetchApi<{ success: boolean }>(`/roles/${roleId}`, {
    method: "DELETE",
    headers,
  });
}

// Group Management
export async function listGroups(token?: string) {
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;
  return fetchApi<GroupListResponse>("/groups", { headers });
}

export async function getGroup(groupId: string, token?: string) {
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;
  return fetchApi<Group>(`/groups/${groupId}`, { headers });
}

export async function createGroup(group: GroupCreate, token?: string) {
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;
  return fetchApi<Group>("/groups", {
    method: "POST",
    body: JSON.stringify(group),
    headers,
  });
}

export async function updateGroup(groupId: string, update: GroupUpdate, token?: string) {
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;
  return fetchApi<Group>(`/groups/${groupId}`, {
    method: "PUT",
    body: JSON.stringify(update),
    headers,
  });
}

export async function deleteGroup(groupId: string, token?: string) {
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;
  return fetchApi<{ success: boolean }>(`/groups/${groupId}`, {
    method: "DELETE",
    headers,
  });
}

// Service Account Management
export async function listServiceAccounts(token?: string) {
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;
  return fetchApi<ServiceAccountListResponse>("/service-accounts", { headers });
}

export async function getServiceAccount(accountId: string, token?: string) {
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;
  return fetchApi<ServiceAccount>(`/service-accounts/${accountId}`, { headers });
}

export async function createServiceAccount(account: ServiceAccountCreate, token?: string) {
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;
  return fetchApi<ServiceAccountWithKey>("/service-accounts", {
    method: "POST",
    body: JSON.stringify(account),
    headers,
  });
}

export async function rotateServiceAccountKey(accountId: string, token?: string) {
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;
  return fetchApi<ServiceAccountWithKey>(`/service-accounts/${accountId}/rotate`, {
    method: "POST",
    headers,
  });
}

export async function deleteServiceAccount(accountId: string, token?: string) {
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;
  return fetchApi<{ success: boolean }>(`/service-accounts/${accountId}`, {
    method: "DELETE",
    headers,
  });
}

// ============================================================================
// Storage Bucket API
// ============================================================================

import type {
  StorageBucket,
  StorageBucketCreate,
  StorageBucketUpdate,
  StorageBucketListResponse,
  StorageBucketHistoryItem,
  StorageCategory,
  NamespaceBucketOverride,
  NamespaceBucketOverrideCreate,
  NamespaceOverrideListResponse,
  BucketConnectivityTestResult,
  ConnectionTestRequest,
  StorageStatusResponse,
  BrowseBucketResponse,
  LogsStorageConfig,
  LogsStorageConfigUpdate,
  UnstructuredStorageConfig,
  UnstructuredStorageConfigUpdate,
  ScanIcebergTablesResponse,
  AdoptIcebergTableItem,
  AdoptIcebergTablesResponse,
} from "@/types/storage";

// Storage Status
export async function getStorageStatus() {
  return fetchApi<StorageStatusResponse>("/storage/status");
}

// Bucket CRUD
export async function listStorageBuckets(
  includeDisabled: boolean = false,
  category?: StorageCategory
) {
  const searchParams = new URLSearchParams();
  if (includeDisabled) searchParams.set("include_disabled", "true");
  if (category) searchParams.set("category", category);
  const query = searchParams.toString();
  return fetchApi<StorageBucketListResponse>(
    `/storage/buckets${query ? `?${query}` : ""}`
  );
}

export async function getStorageBucket(bucketId: string) {
  return fetchApi<StorageBucket>(`/storage/buckets/${bucketId}`);
}

export async function createStorageBucket(bucket: StorageBucketCreate) {
  return fetchApi<StorageBucket>("/storage/buckets", {
    method: "POST",
    body: JSON.stringify(bucket),
  });
}

export async function updateStorageBucket(bucketId: string, update: StorageBucketUpdate) {
  return fetchApi<StorageBucket>(`/storage/buckets/${bucketId}`, {
    method: "PUT",
    body: JSON.stringify(update),
  });
}

export async function deleteStorageBucket(bucketId: string) {
  const response = await fetch(`${API_BASE}/storage/buckets/${bucketId}`, {
    method: "DELETE",
    headers: getToken() ? { Authorization: `Bearer ${getToken()}` } : {},
  });

  if (!response.ok) {
    const error = await response.text();
    return { error: error || `HTTP ${response.status}` };
  }
  return { data: { success: true } };
}

// Bucket Testing
export async function testBucketConnectivity(bucketId: string) {
  return fetchApi<BucketConnectivityTestResult>(`/storage/buckets/${bucketId}/test`, {
    method: "POST",
  });
}

export async function testConnection(request: ConnectionTestRequest) {
  return fetchApi<BucketConnectivityTestResult>("/storage/test-connection", {
    method: "POST",
    body: JSON.stringify(request),
  });
}

// Bucket History
export async function getBucketHistory(bucketId: string, limit: number = 50) {
  return fetchApi<StorageBucketHistoryItem[]>(
    `/storage/buckets/${bucketId}/history?limit=${limit}`
  );
}

// Namespace Overrides
export async function listNamespaceOverrides() {
  return fetchApi<NamespaceOverrideListResponse>("/storage/overrides");
}

export async function createNamespaceOverride(override: NamespaceBucketOverrideCreate) {
  return fetchApi<NamespaceBucketOverride>("/storage/overrides", {
    method: "POST",
    body: JSON.stringify(override),
  });
}

export async function deleteNamespaceOverride(overrideId: number) {
  const response = await fetch(`${API_BASE}/storage/overrides/${overrideId}`, {
    method: "DELETE",
    headers: getToken() ? { Authorization: `Bearer ${getToken()}` } : {},
  });

  if (!response.ok) {
    const error = await response.text();
    return { error: error || `HTTP ${response.status}` };
  }
  return { data: { success: true } };
}

// S3 File Browser
export async function browseBucket(
  bucketId: string,
  params?: {
    prefix?: string;
    max_keys?: number;
    continuation_token?: string;
  }
) {
  const searchParams = new URLSearchParams();
  if (params?.prefix) searchParams.set("prefix", params.prefix);
  if (params?.max_keys) searchParams.set("max_keys", params.max_keys.toString());
  if (params?.continuation_token) {
    searchParams.set("continuation_token", params.continuation_token);
  }

  const query = searchParams.toString();
  return fetchApi<BrowseBucketResponse>(
    `/storage/buckets/${bucketId}/browse${query ? `?${query}` : ""}`
  );
}

// Iceberg Table Discovery
export async function scanBucketIcebergTables(bucketId: string) {
  return fetchApi<ScanIcebergTablesResponse>(
    `/storage/buckets/${bucketId}/scan-iceberg`,
    { method: "POST" }
  );
}

export async function adoptBucketIcebergTables(
  bucketId: string,
  tables: AdoptIcebergTableItem[]
) {
  return fetchApi<AdoptIcebergTablesResponse>(
    `/storage/buckets/${bucketId}/adopt-iceberg`,
    {
      method: "POST",
      body: JSON.stringify({ tables }),
    }
  );
}

/** Open a streaming NDJSON scan. Returns the raw Response; caller is
 * responsible for reading the ReadableStream line-by-line. */
export async function openBucketIcebergScanStream(
  bucketId: string,
  signal?: AbortSignal
): Promise<Response> {
  const token = getToken();
  const headers: Record<string, string> = {
    Accept: "application/x-ndjson",
  };
  if (token) headers.Authorization = `Bearer ${token}`;
  return fetch(`${API_BASE}/storage/buckets/${bucketId}/scan-iceberg/stream`, {
    method: "POST",
    headers,
    signal,
  });
}

// Category-Specific Config
export async function getLogsStorageConfig() {
  return fetchApi<LogsStorageConfig>("/storage/logs/config");
}

export async function updateLogsStorageConfig(update: LogsStorageConfigUpdate) {
  return fetchApi<LogsStorageConfig>("/storage/logs/config", {
    method: "PUT",
    body: JSON.stringify(update),
  });
}

export async function getUnstructuredStorageConfig() {
  return fetchApi<UnstructuredStorageConfig>("/storage/unstructured/config");
}

export async function updateUnstructuredStorageConfig(update: UnstructuredStorageConfigUpdate) {
  return fetchApi<UnstructuredStorageConfig>("/storage/unstructured/config", {
    method: "PUT",
    body: JSON.stringify(update),
  });
}

// ============================================================================
// Scheduled Ingestion API
// ============================================================================

import type {
  ScheduledIngestionCreate,
  ScheduledIngestionListFilters,
  QuickScheduleRequest,
} from "@/types/ingestion";
import type { Job, JobListResponse } from "@/types/scheduler";

/**
 * Create a new scheduled ingestion job.
 */
export async function createScheduledIngestion(
  config: ScheduledIngestionCreate
): Promise<ApiResponse<Job>> {
  return fetchApi<Job>("/ingest/schedule", {
    method: "POST",
    body: JSON.stringify(config),
  });
}

/**
 * List scheduled ingestion jobs.
 */
export async function listScheduledIngestions(
  filters?: ScheduledIngestionListFilters
): Promise<ApiResponse<JobListResponse>> {
  const searchParams = new URLSearchParams();

  if (filters?.source_type) {
    searchParams.set("source_type", filters.source_type);
  }
  if (filters?.target_table) {
    searchParams.set("target_table", filters.target_table);
  }
  if (filters?.status) {
    searchParams.set("status", filters.status);
  }
  if (filters?.search) {
    searchParams.set("search", filters.search);
  }
  if (filters?.page) {
    searchParams.set("page", String(filters.page));
  }
  if (filters?.limit) {
    searchParams.set("limit", String(filters.limit));
  }

  const query = searchParams.toString();
  return fetchApi<JobListResponse>(
    `/ingest/schedules${query ? `?${query}` : ""}`
  );
}

/**
 * Create a scheduled ingestion from server source config.
 * Convenience method for scheduling from the "Schedule" button.
 */
export async function scheduleFromConfig(
  config: QuickScheduleRequest
): Promise<ApiResponse<Job>> {
  return fetchApi<Job>("/ingest/schedule/from-config", {
    method: "POST",
    body: JSON.stringify(config),
  });
}

// ============================================================================
// Schema Evolution API (Iceberg Phase 2)
// ============================================================================

import type {
  AddColumnRequest,
  RenameColumnRequest,
  UpdateColumnRequest,
  ReorderColumnRequest,
  SchemaUpdateResponse,
  SchemaHistoryResponse,
  DeleteRowsRequest,
  DeleteRowsResponse,
  OverwriteRowsRequest,
  OverwriteRowsResponse,
  RollbackRequest,
  RollbackResponse,
  PartitionSpec,
} from "@/types/tables";

/**
 * Add a new column to a table.
 */
export async function addColumn(
  namespace: string,
  tableName: string,
  request: AddColumnRequest
): Promise<ApiResponse<SchemaUpdateResponse>> {
  return fetchApi<SchemaUpdateResponse>(
    `/tables/${namespace}/${tableName}/schema/columns`,
    {
      method: "POST",
      body: JSON.stringify(request),
    }
  );
}

/**
 * Drop a column from a table.
 * Cannot drop columns used in partition spec.
 */
export async function dropColumn(
  namespace: string,
  tableName: string,
  columnName: string
): Promise<ApiResponse<SchemaUpdateResponse>> {
  return fetchApi<SchemaUpdateResponse>(
    `/tables/${namespace}/${tableName}/schema/columns/${columnName}`,
    {
      method: "DELETE",
    }
  );
}

/**
 * Rename a column in a table.
 */
export async function renameColumn(
  namespace: string,
  tableName: string,
  columnName: string,
  request: RenameColumnRequest
): Promise<ApiResponse<SchemaUpdateResponse>> {
  return fetchApi<SchemaUpdateResponse>(
    `/tables/${namespace}/${tableName}/schema/columns/${columnName}/rename`,
    {
      method: "PUT",
      body: JSON.stringify(request),
    }
  );
}

/**
 * Update a column's properties (type, doc, nullability).
 * Type widening is only allowed for int→long, float→double.
 */
export async function updateColumn(
  namespace: string,
  tableName: string,
  columnName: string,
  request: UpdateColumnRequest
): Promise<ApiResponse<SchemaUpdateResponse>> {
  return fetchApi<SchemaUpdateResponse>(
    `/tables/${namespace}/${tableName}/schema/columns/${columnName}`,
    {
      method: "PATCH",
      body: JSON.stringify(request),
    }
  );
}

/**
 * Reorder a column in the table schema.
 * Position can be "first" or "after:{column_name}".
 */
export async function reorderColumn(
  namespace: string,
  tableName: string,
  columnName: string,
  request: ReorderColumnRequest
): Promise<ApiResponse<SchemaUpdateResponse>> {
  return fetchApi<SchemaUpdateResponse>(
    `/tables/${namespace}/${tableName}/schema/columns/${columnName}/position`,
    {
      method: "PUT",
      body: JSON.stringify(request),
    }
  );
}

/**
 * Get the schema version history for a table.
 */
export async function getSchemaHistory(
  namespace: string,
  tableName: string
): Promise<ApiResponse<SchemaHistoryResponse>> {
  return fetchApi<SchemaHistoryResponse>(
    `/tables/${namespace}/${tableName}/schema/history`
  );
}

// ============================================================================
// Row-Level Operations API (Iceberg Phase 2)
// ============================================================================

/**
 * Delete rows from a table matching a filter expression.
 * Requires a non-empty filter and explicit confirmation.
 */
export async function deleteRows(
  namespace: string,
  tableName: string,
  request: DeleteRowsRequest
): Promise<ApiResponse<DeleteRowsResponse>> {
  return fetchApi<DeleteRowsResponse>(
    `/tables/${namespace}/${tableName}/data`,
    {
      method: "DELETE",
      body: JSON.stringify(request),
    }
  );
}

/**
 * Overwrite rows matching a filter with new data.
 * Data format is columnar: {"col1": [...], "col2": [...]}
 */
export async function overwriteRows(
  namespace: string,
  tableName: string,
  request: OverwriteRowsRequest
): Promise<ApiResponse<OverwriteRowsResponse>> {
  return fetchApi<OverwriteRowsResponse>(
    `/tables/${namespace}/${tableName}/data`,
    {
      method: "PUT",
      body: JSON.stringify(request),
    }
  );
}

// ============================================================================
// Time Travel API (Iceberg Phase 1)
// ============================================================================

/**
 * Rollback a table to a previous snapshot.
 */
export async function rollbackTable(
  namespace: string,
  tableName: string,
  request: RollbackRequest
): Promise<ApiResponse<RollbackResponse>> {
  return fetchApi<RollbackResponse>(
    `/tables/${namespace}/${tableName}/rollback`,
    {
      method: "POST",
      body: JSON.stringify(request),
    }
  );
}

// ============================================================================
// Partition Spec API (Iceberg Phase 1)
// ============================================================================

/**
 * Get the partition specification for a table.
 * Returns partition fields with transforms, or empty array if not partitioned.
 */
export async function getTablePartitionSpec(
  namespace: string,
  tableName: string
): Promise<ApiResponse<PartitionSpec>> {
  return fetchApi<PartitionSpec>(`/tables/${namespace}/${tableName}/partitions`);
}

// ============================================================================
// Time Travel Query API (Iceberg Phase 1)
// ============================================================================

/**
 * Get table data with optional time travel parameters.
 * Query data at a specific snapshot or timestamp.
 *
 * @param catalog - Catalog name
 * @param namespace - Namespace name
 * @param tableName - Table name
 * @param params - Query parameters including limit, snapshot_id (as string to preserve precision), as_of timestamp
 */
export async function getTableDataWithTimeTravel(
  catalog: string,
  namespace: string,
  tableName: string,
  params?: { limit?: number; snapshot_id?: string; as_of?: string }
): Promise<ApiResponse<QueryResult & { total_count: number }>> {
  const searchParams = new URLSearchParams();
  if (params?.limit) searchParams.set("limit", String(params.limit));
  if (params?.snapshot_id) searchParams.set("snapshot_id", params.snapshot_id);
  if (params?.as_of) searchParams.set("as_of", params.as_of);

  const query = searchParams.toString();
  return fetchApi<QueryResult & { total_count: number }>(
    `/data/${catalog}/${namespace}/${tableName}${query ? `?${query}` : ""}`
  );
}

// ============================================================================
// Personal API Keys
// ============================================================================

import type {
  PersonalApiKey,
  PersonalApiKeyCreate,
  PersonalApiKeyWithKey,
  PersonalApiKeyListResponse,
} from "@/types/api-keys";

// UUID validation for API key IDs
const UUID_REGEX = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function isValidUUID(id: string): boolean {
  return UUID_REGEX.test(id);
}

/**
 * List all personal API keys for the current user.
 */
export async function listPersonalApiKeys() {
  return fetchApi<PersonalApiKeyListResponse>("/api-keys");
}

/**
 * Create a new personal API key.
 * The full key is only returned once - store it securely!
 */
export async function createPersonalApiKey(data: PersonalApiKeyCreate) {
  return fetchApi<PersonalApiKeyWithKey>("/api-keys", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

/**
 * Get details of a specific personal API key.
 * Note: The actual key value is not returned.
 */
export async function getPersonalApiKey(keyId: string) {
  if (!isValidUUID(keyId)) {
    return { error: "Invalid key ID format" };
  }
  return fetchApi<PersonalApiKey>(`/api-keys/${keyId}`);
}

/**
 * Rotate an existing API key.
 * Generates a new key secret; the old key immediately becomes invalid.
 * The new key is only returned once - store it securely!
 */
export async function rotatePersonalApiKey(keyId: string) {
  if (!isValidUUID(keyId)) {
    return { error: "Invalid key ID format" };
  }
  return fetchApi<PersonalApiKeyWithKey>(`/api-keys/${keyId}/rotate`, {
    method: "POST",
  });
}

/**
 * Revoke (delete) a personal API key.
 * This action cannot be undone.
 */
export async function revokePersonalApiKey(keyId: string) {
  if (!isValidUUID(keyId)) {
    return { error: "Invalid key ID format" };
  }
  return fetchApi<{ success: boolean }>(`/api-keys/${keyId}`, {
    method: "DELETE",
  });
}
