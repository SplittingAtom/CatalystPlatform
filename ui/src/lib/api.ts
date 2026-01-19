/**
 * API client for Catalyst Data Platform
 */

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export interface ApiResponse<T> {
  data?: T;
  error?: string;
}

async function fetchApi<T>(
  endpoint: string,
  options?: RequestInit
): Promise<ApiResponse<T>> {
  try {
    const response = await fetch(`${API_BASE}${endpoint}`, {
      ...options,
      headers: {
        "Content-Type": "application/json",
        ...options?.headers,
      },
    });

    if (!response.ok) {
      const error = await response.text();
      return { error: error || `HTTP ${response.status}` };
    }

    const data = await response.json();
    return { data };
  } catch (error) {
    return { error: String(error) };
  }
}

// Health & Info
export async function getHealth() {
  return fetchApi<{ status: string }>("/health");
}

export async function getInfo() {
  return fetchApi<{
    s3_endpoint: string;
    warehouse: string;
    bucket: string;
    catalog_name: string;
  }>("/info");
}

// Namespaces
export async function getNamespaces() {
  return fetchApi<{ namespaces: string[] }>("/namespaces");
}

export async function createNamespace(domain: string, database: string, quality: string = "bronze") {
  return fetchApi<{ namespace: string }>("/namespaces", {
    method: "POST",
    body: JSON.stringify({
      domain: { name: domain },
      database: { name: database, quality },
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
  return fetchApi<{
    tree: Record<string, { databases: Record<string, { tables: string[]; quality?: string }> }>;
  }>("/catalog/tree");
}

export interface DomainInfo {
  domain: string;
  database_count: number;
  table_count: number;
  databases: Array<{ name: string; table_count: number }>;
}

export interface DatabaseInfo {
  namespace: string;
  domain: string;
  database: string;
  properties: Record<string, string>;
  table_count: number;
  tables: Array<{
    name: string;
    location?: string;
    current_snapshot_id?: number;
    last_updated_ms?: number;
    error?: string;
  }>;
}

export interface FullTableInfo {
  identifier: string;
  domain: string;
  database: string;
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
  snapshots: Array<{
    snapshot_id: number;
    parent_snapshot_id: number | null;
    timestamp_ms: number;
    operation: string | null;
    summary: Record<string, string>;
  }>;
}

export async function getDomainInfo(domain: string) {
  return fetchApi<DomainInfo>(`/catalog/domain/${domain}`);
}

export async function getDatabaseInfo(domain: string, database: string) {
  return fetchApi<DatabaseInfo>(`/catalog/database/${domain}/${database}`);
}

export async function getFullTableInfo(domain: string, database: string, table: string) {
  return fetchApi<FullTableInfo>(`/catalog/table/${domain}/${database}/${table}`);
}

// Query
export interface QueryResult {
  schema: Array<{ name: string; type: string }>;
  data: Record<string, unknown[]>;
  row_count: number;
}

export async function executeSql(sql: string) {
  return fetchApi<QueryResult>("/query/sql", {
    method: "POST",
    body: JSON.stringify({ sql }),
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
export type WorkloadModule = "catalog" | "ingestion" | "wrangling" | "query";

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

// Polars Wrangling
export interface Operation {
  id?: string;
  type: string;
  config: Record<string, unknown>;
  enabled?: boolean;
}

export interface SessionState {
  session_id: string;
  source_table: string;
  schema: Array<{ name: string; dtype: string }>;
  row_count: number;
  history_length: number;
  can_undo: boolean;
  applied_operations: Operation[];
}

export async function startSession(sourceTable: string) {
  return fetchApi<{
    session_id: string;
    schema: Array<{ name: string; dtype: string }>;
    row_count: number;
    data: Record<string, unknown[]>;
  }>(`/polars/session/start?source_table=${encodeURIComponent(sourceTable)}`, {
    method: "POST",
  });
}

export async function getSession(sessionId: string) {
  return fetchApi<SessionState>(`/polars/session/${sessionId}`);
}

export async function executeOperations(
  sessionId: string,
  operations: Operation[],
  preview: boolean = true,
  limit: number = 1000
) {
  return fetchApi<{
    schema: Array<{ name: string; dtype: string }>;
    row_count: number;
    data: Record<string, unknown[]>;
    applied: boolean;
    error?: string;
  }>(`/polars/session/${sessionId}/execute`, {
    method: "POST",
    body: JSON.stringify({ operations, preview, limit }),
  });
}

export async function undoOperation(sessionId: string) {
  return fetchApi<{
    success: boolean;
    schema?: Array<{ name: string; dtype: string }>;
    row_count?: number;
    data?: Record<string, unknown[]>;
    can_undo?: boolean;
  }>(`/polars/session/${sessionId}/undo`, {
    method: "POST",
  });
}

export async function resetSession(sessionId: string) {
  return fetchApi<{
    success: boolean;
    schema: Array<{ name: string; dtype: string }>;
    row_count: number;
    data: Record<string, unknown[]>;
  }>(`/polars/session/${sessionId}/reset`, {
    method: "POST",
  });
}

export async function saveToTable(
  sessionId: string,
  targetTable: string,
  mode: "overwrite" | "append" = "overwrite"
) {
  return fetchApi<{ success: boolean; rows_written: number; error?: string }>(
    `/polars/session/${sessionId}/save`,
    {
      method: "POST",
      body: JSON.stringify({ target_table: targetTable, mode }),
    }
  );
}

export async function generateCode(sessionId: string, operations: Operation[]) {
  return fetchApi<{ code: string }>(`/polars/session/${sessionId}/code`, {
    method: "POST",
    body: JSON.stringify({ operations }),
  });
}

// Ingestion
export async function previewFile(file: File, fileType: string, limit: number = 100) {
  const formData = new FormData();
  formData.append("file", file);

  const response = await fetch(
    `${API_BASE}/ingest/preview?file_type=${fileType}&limit=${limit}`,
    {
      method: "POST",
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

  const response = await fetch(
    `${API_BASE}/ingest/${namespace}/${table}/${fileType}?mode=${mode}`,
    {
      method: "POST",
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

  const response = await fetch(`${API_BASE}/ingest/bulk/preview`, {
    method: "POST",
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

  const response = await fetch(
    `${API_BASE}/ingest/bulk?domain=${encodeURIComponent(domain)}&database=${encodeURIComponent(database)}&quality=${encodeURIComponent(quality)}`,
    {
      method: "POST",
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
